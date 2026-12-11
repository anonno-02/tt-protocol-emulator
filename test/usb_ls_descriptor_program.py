"""Build low-speed endpoint-zero control-transfer demos."""

from assembler import Assembler
from uart_program import (
    HALT, branch_bit, branch_byte, branch_eq, call, data_read, data_seek, data_write,
    jump, load_byte, print_upload, sample_in, set_pins, wait_clocks, wait_edge,
)
from usb_ls_program import _crc16
from usb_ls_setup_program import _line_symbols, endpoint_zero_token

REQUEST = bytes.fromhex("8006000300000400")
LANGUAGE_DESCRIPTOR = bytes.fromhex("04030904")
DEVICE_REQUEST = bytes.fromhex("8006000100001200")
# This simulation profile keeps the two long wire images similar enough to patch in place.
DEVICE_DESCRIPTOR = bytes.fromhex("1201000100000008 0601000100000008 0601")
COMPLETE, ERROR, SHIFT_ZERO = 4, 5, 7
BIT_CLOCKS = (13, 13, 14, 13, 13, 14, 13, 14)
END = 0xFF  # Eight consecutive J states cannot occur in stuffed USB data.


def _wire_bytes(packet):
    levels = _line_symbols(packet)
    if len(levels) % 8:
        raise ValueError("The control-transfer profile needs byte-aligned wire symbols")
    return bytes(sum((level == 1) << (7 - index) for index, level in enumerate(levels[i:i + 8]))
                 for i in range(0, len(levels), 8))


def usb_ls_get_descriptor():
    """Return the program and templates for the complete four-byte language descriptor."""
    return _control_transfer(REQUEST, LANGUAGE_DESCRIPTOR)


def usb_ls_get_device_descriptor():
    """Return the program and templates for all 18 device descriptor bytes."""
    return _control_transfer(DEVICE_REQUEST, DEVICE_DESCRIPTOR)


def usb_ls_set_address(address):
    """Build a SET_ADDRESS transfer from zero to a preconfigured address."""
    if type(address) is not int or not 1 <= address <= 127:
        raise ValueError("The configured USB address must be 1–127")
    return _control_transfer(bytes((0, 5, address, 0, 0, 0, 0, 0)), new_address=address)


def _control_transfer(request, descriptor=b"", *, new_address=None):
    program = Assembler()
    emit, label, target = program.emit, program.label, program.target
    references = bytearray()
    sync = _wire_bytes(b"\x80")[0]
    pid_register, expected_register = 0, 1
    tx_register, count_register = 2, 3
    complete, error = 1 << COMPLETE, 1 << ERROR
    outputs = complete | error | (1 << SHIFT_ZERO)

    def store(data):
        if sync in data or END in data:
            raise ValueError("Control-transfer profile collides with a reserved wire byte")
        address = len(references)
        references.extend(data + bytes((END,)))
        return address

    def branch_bus(levels, destination):
        target(lambda address: 0xD00000 | (levels << 7) | address, destination)

    def data_packet(pid, payload):
        return bytes((0x80, pid)) + payload + _crc16(payload)

    token_tail = store(_wire_bytes(endpoint_zero_token(0x2D, 0))[2:])
    setup_tail = store(_wire_bytes(data_packet(0xC3, request))[2:])
    status_wire = _wire_bytes(data_packet(0x4B, b""))
    status_tail = store(status_wire[2:]) if new_address is None else store(status_wire[1:])
    ack_address = store(_wire_bytes(b"\x80\xD2")[1:])
    chunks = [descriptor[start:start + 8] for start in range(0, len(descriptor), 8)]
    wire_chunks = [
        _wire_bytes(data_packet(0xC3 if index % 2 else 0x4B, chunk))[1:]
        for index, chunk in enumerate(chunks)
    ]
    if new_address is None:
        descriptor_address = store(wire_chunks[0])
    else:
        new_token_tail = store(_wire_bytes(endpoint_zero_token(0x69, new_address))[2:])
        nak_address = store(_wire_bytes(b"\x80\x5a")[1:])
    empty_tail = ack_address + 1

    def receive_args(pid, address):
        return data_seek(address), load_byte(_wire_bytes(bytes((0x80, pid)))[1])

    def receive(pid, address):
        emit(*receive_args(pid, address))
        target(call, "receive")

    def transmit(address):
        emit(data_seek(address))
        target(call, "transmit")

    def patch_packet(previous, following):
        next_address = None
        for offset, value in enumerate(following + bytes((END,))):
            if value == previous[offset]:
                continue
            address = descriptor_address + offset
            if address != next_address:
                emit(data_seek(address))
            emit(load_byte(value), data_write())
            next_address = address + 1

    target(jump, "main")
    label("short_bit")
    # BRANCH_BYTE has a four-bit target, so this common tail lives below slot 16.
    emit(0xC00008 | count_register, 0xC00000 | tx_register, wait_clocks(1))
    target(jump, "send_bit")
    label("next_tx_byte")
    emit(data_read())
    target(branch_eq, "transmit_end", END)
    label("prepare_tx_byte")
    emit(0xC00008 | tx_register, load_byte(1), 0xC00008 | count_register, 0xC00000 | tx_register)
    label("send_bit")
    target(branch_bit, "send_j", 7, 1)
    drive_j = set_pins(3, enables=3, levels=1)
    emit(set_pins(3, enables=3, levels=2))
    target(jump, "advance_bit")
    label("send_j")
    emit(drive_j, wait_clocks(1))
    label("advance_bit")
    # The feedback pad is held low, so SAMPLE_IN shifts in a zero.
    emit(sample_in(SHIFT_ZERO), 0xC00008 | tx_register, 0xC00000 | count_register,
         sample_in(SHIFT_ZERO))
    target(branch_eq, "next_tx_byte", 0)
    # An extra clock on bits 2 and 5, plus the byte rollover, makes 107 clocks per byte.
    target(branch_byte, "short_bit", 0x24, 0)
    target(jump, "short_bit")

    label("transmit")
    emit(wait_clocks(30), load_byte(sync))
    target(jump, "prepare_tx_byte")
    label("transmit_end")
    emit(wait_clocks(5), set_pins(3, enables=3, levels=0), wait_clocks(26),
         drive_j, wait_clocks(12), set_pins(3, enables=0, levels=0))
    label("return")
    emit(0xA40000)

    label("main")
    emit(set_pins(outputs, enables=outputs, levels=0))
    if new_address is None:
        receive(0x2D, token_tail)  # SETUP to address zero, endpoint zero.
        receive(0xC3, setup_tail)
        transmit(ack_address)
        for index, wire in enumerate(wire_chunks):
            if index:
                patch_packet(wire_chunks[index - 1] + bytes((END,)), wire)
            if len(chunks) == 1:
                receive(0x69, token_tail)
            else:
                target(call, "receive_in")
            transmit(descriptor_address)
            if len(chunks) == 1:
                receive(0xD2, empty_tail)
            else:
                target(call, "receive_ack")
        receive(0xE1, token_tail)  # OUT.
        receive(0x4B, status_tail)  # DATA1 with zero payload bytes.
        transmit(ack_address)
        emit(set_pins(complete, enables=complete, levels=complete), HALT)
    else:
        label("listen_setup")
        receive(0x2D, token_tail)
        target(branch_eq, "listen_setup", 0)
        receive(0xC3, setup_tail)
        target(branch_eq, "listen_setup", 0)
        transmit(ack_address)
        label("status_at_zero")
        receive(0x69, token_tail)
        target(branch_eq, "status_at_zero", 0)
        transmit(status_tail)
        receive(0xD2, empty_tail)
        target(branch_eq, "status_at_zero", 0)

        # Only a valid host ACK reaches this point and changes the token filter.
        emit(set_pins(complete, enables=complete, levels=complete))
        label("listen_new_address")
        receive(0x69, new_token_tail)
        target(branch_eq, "listen_new_address", 0)
        transmit(nak_address)  # Endpoint zero has no data pending after the transfer.
        target(jump, "listen_new_address")

    if len(chunks) > 1:
        label("receive_in")
        emit(*receive_args(0x69, token_tail))
        target(jump, "receive")
        label("receive_ack")
        emit(*receive_args(0xD2, empty_tail))
    label("receive")
    emit(0xC00008 | pid_register, load_byte(sync), 0xC00008 | expected_register,
         wait_edge(0, 0, other_level=1), wait_clocks(2))
    label("sample_byte")
    for period in BIT_CLOCKS[:-1]:
        emit(sample_in(0), wait_clocks(period - 1))
    emit(sample_in(0))
    target(lambda address: 0xC80000 | (expected_register << 7) | address, "matched_byte")
    target(jump, "fail" if new_address is None else "discard_packet")
    label("matched_byte")
    target(branch_eq, "expect_pid", sync)
    emit(data_read())
    target(branch_eq, "receive_end", END)
    label("save_expected")
    emit(0xC00008 | expected_register, wait_clocks(7))
    target(jump, "sample_byte")
    label("expect_pid")
    emit(0xC00000 | pid_register, wait_clocks(1))
    target(jump, "save_expected")
    label("receive_end")
    emit(wait_clocks(10))
    branch_bus(0, "second_se0")
    target(jump, "fail" if new_address is None else "discard_eop")
    label("second_se0")
    emit(wait_clocks(12))
    branch_bus(0, "receive_j")
    target(jump, "fail" if new_address is None else "discard_eop")
    label("receive_j")
    emit(wait_clocks(12))
    branch_bus(1, "return")
    if new_address is None:
        label("fail")
        emit(set_pins(error, enables=error, levels=error), HALT)
    else:
        # On a mismatch, finish the foreign packet before returning to the caller.
        label("discard_packet")
        branch_bus(0, "discard_eop")
        target(jump, "discard_packet")
        label("discard_eop")
        branch_bus(1, "receive_miss")
        target(jump, "discard_eop")
        label("receive_miss")
        emit(load_byte(0))
        target(jump, "return")

    return program.assemble(), bytes(references)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate a low-speed USB control-transfer upload.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--device", action="store_true", help="Serve all 18 device descriptor bytes.")
    mode.add_argument("--set-address", type=int, metavar="ADDRESS", help="Set a configured USB address.")
    args = parser.parse_args()
    try:
        if args.set_address is not None:
            instructions, data = usb_ls_set_address(args.set_address)
        else:
            instructions, data = usb_ls_get_device_descriptor() if args.device else usb_ls_get_descriptor()
    except ValueError as error:
        parser.error(str(error))
    print_upload(instructions, data=data)
