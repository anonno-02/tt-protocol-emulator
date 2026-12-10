"""Build SPI controller exchanges for Vicarius."""

import argparse

from assembler import Assembler
from uart_program import (
    DATA_BUFFER_BYTES, HALT, branch_bit, branch_data_end, branch_eq, call,
    data_read, data_write, drive, jump, load_byte, print_upload, sample_in,
    wait_clocks,
)

MOSI, MISO, SCK, CS_N, MATCH = range(5)
HALF_BIT_CLOCKS = 100  # 100 kHz at a 20 MHz engine clock.
RECORD_BYTES = 3  # Transmit byte, expected reply, captured reply.
MAX_PACKET_BYTES = DATA_BUFFER_BYTES // RECORD_BYTES


def spi_exchange(tx_byte, expected_rx):
    if not 0 <= tx_byte <= 0xFF or not 0 <= expected_rx <= 0xFF:
        raise ValueError("SPI exchange requires two byte values")

    half = HALF_BIT_CLOCKS
    program = Assembler(pins={"MOSI": MOSI, "MISO": MISO, "SCK": SCK, "CS_N": CS_N, "MATCH": MATCH})
    mosi, miso = program.pin("MOSI"), program.pin("MISO")
    clock, select, match = program.pin("SCK"), program.pin("CS_N"), program.pin("MATCH")
    program.emit(drive(1, 1, select), drive(0, 1, clock), drive(0, 1, select))
    for bit in range(7, -1, -1):
        program.emit(
            drive((tx_byte >> bit) & 1, half - 1, mosi),
            drive(1, 1, clock),
            sample_in(miso),
            drive(1, half - 2, clock),
            drive(0, 1 if bit else half, clock),
        )

    program.emit(drive(1, 1, select))
    program.target(branch_eq, "reply_matches", expected_rx)
    program.emit(drive(0, 1, match), HALT)
    program.label("reply_matches")
    program.emit(drive(1, 1, match), HALT)
    return program.assemble()


def spi_packet(tx, expected_rx, *, mode=0):
    """Return a program and preloaded records for a buffered SPI exchange."""
    tx, expected_rx = tuple(tx), tuple(expected_rx)
    if type(mode) is not int or mode not in range(4):
        raise ValueError("SPI mode must be 0–3")
    if not 1 <= len(tx) <= MAX_PACKET_BYTES or len(tx) != len(expected_rx):
        raise ValueError(f"SPI requires equal transmit and reply lengths of 1–{MAX_PACKET_BYTES} bytes")
    if any(type(byte) is not int or not 0 <= byte <= 0xFF for byte in (*tx, *expected_rx)):
        raise ValueError("SPI packet data must contain byte values")

    records = bytes(value for tx_byte, rx_byte in zip(tx, expected_rx)
                    for value in (tx_byte, rx_byte, 0))
    idle, phase = mode >> 1, mode & 1
    active = 1 - idle
    half = HALF_BIT_CLOCKS
    tx_register, rx_register, all_matched = range(3)
    program = Assembler(pins={"MOSI": MOSI, "MISO": MISO, "SCK": SCK, "CS_N": CS_N, "MATCH": MATCH})
    mosi, miso = program.pin("MOSI"), program.pin("MISO")
    clock, select, match = program.pin("SCK"), program.pin("CS_N"), program.pin("MATCH")
    emit, label, target = program.emit, program.label, program.target

    def set_mosi(bit):
        # Both paths reach the following instruction in three clocks.
        target(branch_bit, f"mosi_high_{bit}", bit, 1)
        emit(drive(0, 1, mosi))
        target(jump, f"mosi_ready_{bit}")
        label(f"mosi_high_{bit}")
        emit(drive(1, 2, mosi))
        label(f"mosi_ready_{bit}")

    def sample_on_edge(level):
        emit(drive(level, 1, clock))
        target(call, "sample_miso")
        # Edge, CALL, four shifter instructions and RETURN take seven clocks.
        emit(wait_clocks(half - 7))

    emit(drive(1, 1, select), drive(idle, 1, clock),
         load_byte(1), 0xC00008 | all_matched, drive(0, half, select))
    label("next_byte")
    emit(data_read(), 0xC00008 | tx_register)
    for bit in range(7, -1, -1):
        if phase:
            emit(drive(active, 1, clock))
            set_mosi(bit)
            emit(wait_clocks(half - 4))
            sample_on_edge(idle)
        else:
            set_mosi(bit)
            sample_on_edge(active)
            emit(drive(idle, half - 3, clock))

    # Save the captured byte after its expected value in the same buffer record.
    emit(data_read())
    target(lambda address: 0xC80000 | (rx_register << 7) | address, "save_reply")
    emit(load_byte(0), 0xC00008 | all_matched)
    label("save_reply")
    emit(0xC00000 | rx_register, data_write())
    target(branch_data_end, "finish")
    target(jump, "next_byte")

    label("finish")
    emit(drive(1, 1, select), 0xC00000 | all_matched)
    target(branch_eq, "matched", 1)
    emit(drive(0, 1, match), HALT)
    label("matched")
    emit(drive(1, 1, match), HALT)

    label("sample_miso")
    emit(0xC00000 | rx_register, sample_in(miso), 0xC00008 | rx_register,
         0xC00000 | tx_register, 0xA40000)
    return program.assemble(), records


def parse_packet(text):
    try:
        return tuple(int(value.strip(), 0) for value in text.split(","))
    except ValueError as error:
        raise argparse.ArgumentTypeError("Use a comma-separated list of byte values") from error


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Print an SPI upload frame.")
    parser.add_argument("tx", type=parse_packet, help="Comma-separated bytes to transmit")
    parser.add_argument("expected_rx", type=parse_packet, help="Comma-separated expected reply bytes")
    parser.add_argument("--mode", type=int, choices=range(4), help="SPI mode (default 0)")
    args = parser.parse_args()
    try:
        if args.mode is None and len(args.tx) == len(args.expected_rx) == 1:
            print_upload(spi_exchange(args.tx[0], args.expected_rx[0]))
        else:
            program, data = spi_packet(args.tx, args.expected_rx, mode=args.mode or 0)
            print_upload(program, data=data)
    except ValueError as error:
        parser.error(str(error))
