"""Build SPI controller exchanges for Vicarius."""

import argparse

from assembler import Assembler
from burst_program import burst_transfer, configure_burst
from uart_program import (
    DATA_BUFFER_BYTES, HALT, MAX_DATA_BYTES, branch_bit, branch_data_end, branch_eq, call,
    data_read, data_seek, data_write, drive, jump, load_byte, print_upload, sample_in,
    wait_clocks,
)

MOSI, MISO, SCK, CS_N, MATCH = range(5)
SPI_HZ = 100_000
HALF_BIT_CLOCKS = 20_000_000 // (2 * SPI_HZ)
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


def spi_packet(tx, expected_rx, *, mode=0, core_mhz=20):
    """Return a program and preloaded records for a buffered SPI exchange."""
    tx, expected_rx = tuple(tx), tuple(expected_rx)
    if type(mode) is not int or mode not in range(4):
        raise ValueError("SPI mode must be 0–3")
    if core_mhz not in (20, 60):
        raise ValueError("SPI core clock must be 20 or 60 MHz")
    if not 1 <= len(tx) <= MAX_PACKET_BYTES or len(tx) != len(expected_rx):
        raise ValueError(f"SPI requires equal transmit and reply lengths of 1–{MAX_PACKET_BYTES} bytes")
    if any(type(byte) is not int or not 0 <= byte <= 0xFF for byte in (*tx, *expected_rx)):
        raise ValueError("SPI packet data must contain byte values")

    records = bytes(value for tx_byte, rx_byte in zip(tx, expected_rx)
                    for value in (tx_byte, rx_byte, 0))
    idle, phase = mode >> 1, mode & 1
    active = 1 - idle
    half = core_mhz * 1_000_000 // (2 * SPI_HZ)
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


def spi_burst_packet(tx, expected_rx, *, mode, core_mhz=60, bus_hz=SPI_HZ, start=0,
                     lsb_first=False, start_delay_clocks=0, mark_match=False):
    """Use the hardware shifter and compare the replies after releasing CS."""
    tx, expected_rx = bytes(tx), bytes(expected_rx)
    if mode not in range(4) or core_mhz not in (20, 60):
        raise ValueError("Use SPI mode 0–3 and a 20 or 60 MHz core")
    if not tx or len(tx) != len(expected_rx) or not 0 <= start <= MAX_DATA_BYTES - len(tx):
        raise ValueError("SPI requires equal, nonempty transmit and reply lengths that fit the buffer")
    if type(bus_hz) is not int or bus_hz <= 0:
        raise ValueError("SPI bus frequency must be a positive integer")
    half, remainder = divmod(core_mhz * 1_000_000, 2 * bus_hz)
    if remainder or not 4 <= half <= 4095:
        raise ValueError("SPI frequency must give an integer half-period of 4–4095 core clocks")

    idle, phase = mode >> 1, mode & 1
    program = Assembler()
    if start_delay_clocks:
        program.emit(wait_clocks(start_delay_clocks))
    program.emit(drive(1, 1, CS_N), drive(idle, 1, SCK), data_seek(start),
                 *configure_burst(half, clock=SCK, tx=MOSI, rx=MISO, idle_high=bool(idle),
                                  sample_trailing=bool(phase), lsb_first=lsb_first),
                 drive(0, 1, CS_N), burst_transfer(len(tx)), drive(1, 1, CS_N))
    program.target(branch_eq, "check_reply", 0)
    program.target(jump, "mismatch")
    program.label("check_reply")
    # The burst leaves the software data pointer at the start of the replies.
    for index, expected in enumerate(expected_rx):
        program.emit(data_read())
        program.target(branch_eq, f"reply_{index}", expected)
        program.target(jump, "mismatch")
        program.label(f"reply_{index}")
    program.label("matched_reply")
    program.emit(drive(1, 1, MATCH), HALT)
    program.label("mismatch")
    program.emit(drive(0, 1, MATCH), HALT)
    return program.assemble(markers={"matched_reply": 1} if mark_match else None), bytes(start) + tx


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
    parser.add_argument("--core-mhz", type=int, choices=(20, 60), default=20)
    parser.add_argument("--hardware-burst", action="store_true", help="Use the buffered serial datapath")
    args = parser.parse_args()
    try:
        if args.hardware_burst:
            program, data = spi_burst_packet(args.tx, args.expected_rx, mode=args.mode or 0,
                                             core_mhz=args.core_mhz)
            print_upload(program, data=data, extended=True)
        elif args.core_mhz == 20 and args.mode is None and len(args.tx) == len(args.expected_rx) == 1:
            print_upload(spi_exchange(args.tx[0], args.expected_rx[0]))
        else:
            program, data = spi_packet(args.tx, args.expected_rx, mode=args.mode or 0, core_mhz=args.core_mhz)
            print_upload(program, data=data)
    except ValueError as error:
        parser.error(str(error))
