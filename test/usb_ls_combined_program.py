"""Build one low-speed USB upload for SET_ADDRESS and a device descriptor read."""

from assembler import Assembler
from uart_program import (
    HALT, branch_bit, branch_eq, call, data_read, data_seek, data_write, jump,
    load_byte, print_upload, sample_in, set_pins, wait_clocks, wait_edge,
)
from usb_ls_descriptor_program import COMPLETE, DEVICE_REQUEST, END, SHIFT_ZERO, _wire_bytes
from usb_ls_program import _crc16
from usb_ls_setup_program import endpoint_zero_token


ADDRESS = 113
DESCRIPTOR = bytes.fromhex("1201000100000008 1201000100000008 1201")
SHIFT_ONE = 6


def usb_ls_address_and_descriptor():
    """Return the combined 128-word program and its 32-byte preload."""
    program = Assembler()
    emit, label, target = program.emit, program.label, program.target
    references = bytearray()
    sync = _wire_bytes(b"\x80")[0]
    pid_register, expected_register, address_committed = 0, 1, 4
    complete = 1 << COMPLETE
    high_feedback = 1 << SHIFT_ONE
    outputs = complete | high_feedback | (1 << SHIFT_ZERO)

    def wire_data(pid, payload=b""):
        return _wire_bytes(bytes((0x80, pid)) + payload + _crc16(payload))

    def store(data):
        if any(marker in data for marker in (sync, END)):
            raise ValueError("Combined profile collides with a reserved wire byte")
        start = len(references)
        references.extend(data + bytes((END,)))
        return start

    def patch(start, previous, following, next_address=None):
        for offset, value in enumerate(following + bytes((END,))):
            if value == previous[offset]:
                continue
            address = start + offset
            if address != next_address:
                emit(data_seek(address))
            emit(load_byte(value), data_write())
            next_address = address + 1

    def branch_bus(levels, destination):
        target(lambda pc: 0xD00000 | (levels << 7) | pc, destination)

    def branch_scratch(register, destination):
        target(lambda pc: 0xC80000 | (register << 7) | pc, destination)

    def receive_args(pid, start):
        wire_pid = _wire_bytes(bytes((0x80, pid)))[1]
        # LOAD_PAIR sets scratch 0 to the PID and scratch 1 to SYNC.
        emit(data_seek(start), 0x880000 | (wire_pid << 8) | sync)

    def receive(pid, start):
        receive_args(pid, start)
        target(call, "receive")

    # The terminating byte of ACK sits just before the mutable token template.
    ack = store(_wire_bytes(b"\x80\xd2")[1:])
    empty_tail = ack + 1
    token = store(_wire_bytes(endpoint_zero_token(0x2D, 0))[2:])
    setup_request = bytes((0, 5, ADDRESS, 0, 0, 0, 0, 0))
    setup_data = store(wire_data(0xC3, setup_request)[2:])
    status = store(wire_data(0x4B)[1:])
    chunks = [wire_data(pid, DESCRIPTOR[start:end])[1:]
              for pid, start, end in ((0x4B, 0, 8), (0xC3, 8, 16), (0x4B, 16, 18))]
    descriptor = store(chunks[0])

    target(jump, "main")
    drive_j = set_pins(3, enables=3, levels=1)
    drive_k = set_pins(3, enables=3, levels=2)

    label("next_tx_byte")
    emit(data_read())
    target(branch_eq, "transmit_end", END)
    # Seven 13-clock intervals and a 16-clock rollover make 107 clocks per byte.
    emit(wait_clocks(9))
    label("tx_first_bit")
    target(branch_bit, "tx_first_j", 7, 1)
    emit(drive_k)
    target(jump, "tx_first_advance")
    label("tx_first_j")
    emit(drive_j, wait_clocks(1))
    label("tx_first_advance")
    # The first shift inserts a 1 after the seven remaining data bits.
    emit(sample_in(SHIFT_ONE), wait_clocks(9))
    label("send_bit")
    target(branch_bit, "send_j", 7, 1)
    emit(drive_k)
    target(jump, "advance_bit")
    label("send_j")
    emit(drive_j, wait_clocks(1))
    label("advance_bit")
    # Shift in zeros until only the marker remains at bit 7.
    emit(sample_in(SHIFT_ZERO))
    target(branch_eq, "next_tx_byte", 0x80)
    emit(wait_clocks(7))
    target(jump, "send_bit")

    label("transmit_ack")
    emit(data_seek(ack))
    label("transmit")
    emit(wait_clocks(30), load_byte(sync))
    target(jump, "tx_first_bit")
    label("transmit_end")
    emit(wait_clocks(8), set_pins(3, enables=3, levels=0), wait_clocks(26),
         drive_j, wait_clocks(12), set_pins(3, enables=0, levels=0))
    label("return")
    emit(0xA40000)

    label("transmit_descriptor")
    emit(data_seek(descriptor))
    target(jump, "transmit")

    label("main")
    emit(set_pins(outputs, enables=outputs, levels=high_feedback))
    label("setup")
    receive(0x2D, token)
    receive(0xC3, setup_data)
    target(call, "transmit_ack")
    branch_scratch(address_committed, "descriptor_read")
    target(call, "receive_in")
    emit(data_seek(status))
    target(call, "transmit")
    target(call, "receive_ack")
    # The validated ACK leaves END in the shift register and positions the
    # data pointer at the token template. Switch the address only here.
    emit(0xC00008 | address_committed)
    patch(token, references[token:setup_data], _wire_bytes(endpoint_zero_token(0x69, ADDRESS))[2:],
          next_address=token)
    patch(setup_data, references[setup_data:status], wire_data(0xC3, DEVICE_REQUEST)[2:])
    target(jump, "setup")

    label("descriptor_read")
    for index, wire in enumerate(chunks):
        if index:
            patch(descriptor, chunks[index - 1] + bytes((END,)), wire)
        target(call, "receive_in")
        target(call, "transmit_descriptor")
        target(call, "receive_ack")

    receive(0xE1, token)
    receive(0x4B, status + 1)
    target(call, "transmit_ack")
    emit(set_pins(complete, enables=complete, levels=complete), HALT)

    label("receive_in")
    receive_args(0x69, token)
    target(jump, "receive")
    label("receive_ack")
    receive_args(0xD2, empty_tail)
    label("receive")
    emit(wait_edge(0, 0, other_level=1))
    label("sample_byte")
    # The marker reaches bit 7 after seven input bits. The eighth sample
    # shifts it out and leaves the complete on-wire byte for comparison.
    emit(load_byte(1))
    label("sample_bit")
    target(branch_bit, "last_rx_bit", 7, 1)
    emit(sample_in(0), wait_clocks(10))
    target(jump, "sample_bit")
    label("last_rx_bit")
    emit(sample_in(0))
    branch_scratch(expected_register, "matched_byte")
    target(jump, "fail")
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
    target(jump, "fail")
    label("second_se0")
    emit(wait_clocks(12))
    branch_bus(0, "receive_j")
    target(jump, "fail")
    label("receive_j")
    emit(wait_clocks(12))
    branch_bus(1, "return")
    label("fail")
    emit(HALT)

    return program.assemble(), bytes(references)


if __name__ == "__main__":
    instructions, data = usb_ls_address_and_descriptor()
    print_upload(instructions, data=data)
