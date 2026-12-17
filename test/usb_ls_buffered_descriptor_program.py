"""Build a 60 MHz low-speed USB descriptor session using framed bursts."""

from argparse import ArgumentParser

from assembler import Assembler
from burst_program import configure_burst
from uart_program import HALT, branch_eq, branch_pin, call, data_read, data_seek, drive, jump, load_byte, print_upload
from usb_ls_combined_program import CONFIGURATION
from usb_ls_descriptor_program import DEVICE_DESCRIPTOR
from usb_ls_buffered_setup_program import (
    BIT_CLOCKS, D_MINUS, D_PLUS, ERROR, READY, emit_buffered_receive, emit_buffered_reply,
)

COMPLETE = 6
ADDRESS_ACTIVE = 5
RETURN = 0xA40000
ACK = bytes((0x80, 0xD2))
ENDPOINT_PACKET_BYTES = 8


def usb_ls_buffered_get_device_descriptor(address=0, request_length=18, *, set_address_first=False,
                                          include_configuration=False):
    """Build device and optional configuration reads, optionally after SET_ADDRESS."""
    if type(address) is not int or not 0 <= address <= 127:
        raise ValueError("USB address must be 0–127")
    if type(request_length) is not int or not 1 <= request_length <= 0xFFFF:
        raise ValueError("GET_DESCRIPTOR length must be 1–65535")
    if set_address_first and address == 0:
        raise ValueError("SET_ADDRESS requires a new address from 1–127")

    preload = bytearray(ACK)
    if set_address_first:
        status_reply = len(preload)
        preload.extend((0x80, 0x4B))

    def store_descriptor(descriptor):
        replies = []
        descriptor = descriptor[:request_length]
        for offset in range(0, len(descriptor), ENDPOINT_PACKET_BYTES):
            pid = 0xC3 if len(replies) % 2 else 0x4B
            packet = bytes((0x80, pid)) + descriptor[offset:offset + ENDPOINT_PACKET_BYTES]
            replies.append((len(preload), len(packet)))
            preload.extend(packet)
        return replies

    descriptors = [(1, store_descriptor(DEVICE_DESCRIPTOR))]
    if include_configuration:
        descriptors.append((2, store_descriptor(CONFIGURATION)))
    # RX uses the same scratch window for token, request, host ACK and status.
    rx_addr = len(preload)
    program = Assembler()
    program.emit(*configure_burst(BIT_CLOCKS, clock=D_PLUS, tx=D_MINUS, rx=D_MINUS,
                                  idle_high=True, lsb_first=True), drive(1, 1, READY))

    def receive_descriptor_setup(descriptor_type):
        program.label("descriptor_setup_listen")
        emit_buffered_receive(program, "setup_token", rx_addr, bytes((0x80, 0x2D, address, 0)), 5,
                              reject="descriptor_setup_listen" if set_address_first else "reject")
        setup_data = (0x80, 0xC3, 0x80, 0x06, 0, descriptor_type, 0, 0, *request_length.to_bytes(2, "little"))
        emit_buffered_receive(program, "setup_data", rx_addr, setup_data, 16)

    def send_descriptor_packets(replies):
        for packet_addr, length in replies:
            program.target(call, "receive_in")
            emit_buffered_reply(program, packet_addr, length, 16)
            program.target(call, "receive_ack")

    def finish_descriptor_transfer():
        emit_buffered_receive(program, "status_token", rx_addr, bytes((0x80, 0xE1, address, 0)), 5)
        emit_buffered_receive(program, "status_data", rx_addr, bytes((0x80, 0x4B)), 16)
        emit_buffered_reply(program, 0, len(ACK))

    if set_address_first:
        emit_buffered_receive(program, "address_setup_token", rx_addr, bytes.fromhex("802d0000"), 5)
        set_address_request = bytes((0x80, 0xC3, 0, 5, address, 0, 0, 0, 0, 0))
        emit_buffered_receive(program, "address_setup_data", rx_addr, set_address_request, 16)
        emit_buffered_reply(program, 0, len(ACK))
        program.label("address_status_in")
        emit_buffered_receive(program, "address_zero_in", rx_addr, bytes.fromhex("80690000"), 5,
                              reject="address_status_in", status_error="address_wait_j")
        emit_buffered_reply(program, status_reply, 2, 16)
        emit_buffered_receive(program, "address_status_ack", rx_addr, ACK,
                              reject="address_status_in", status_error="address_wait_j")
        program.emit(drive(1, 1, ADDRESS_ACTIVE))

    if include_configuration:
        program.label("next_descriptor")
        program.target(call, "receive_descriptor_setup")
        for descriptor_type, _ in descriptors:
            program.target(branch_eq, f"descriptor_{descriptor_type}", descriptor_type)
        program.target(jump, "reject")
        for descriptor_type, replies in descriptors:
            program.label(f"descriptor_{descriptor_type}")
            emit_buffered_reply(program, 0, len(ACK))
            send_descriptor_packets(replies)
            program.target(call, "descriptor_status")
            # Scratch 0 records which descriptor has already completed its status stage.
            program.emit(0xC00000)
            program.target(branch_eq, "complete", 3 - descriptor_type)
            program.emit(load_byte(descriptor_type), 0xC00008)
            program.target(jump, "next_descriptor")
    else:
        receive_descriptor_setup(1)
        emit_buffered_reply(program, 0, len(ACK))
        send_descriptor_packets(descriptors[0][1])
        finish_descriptor_transfer()

    program.label("complete")
    program.emit(drive(1, 1, COMPLETE), HALT)

    if include_configuration:
        program.label("receive_descriptor_setup")
        receive_descriptor_setup(None)
        program.emit(data_seek(rx_addr + 5), data_read(), RETURN)
        program.label("descriptor_status")
        finish_descriptor_transfer()
        program.emit(RETURN)

    program.label("receive_in")
    emit_buffered_receive(program, "in_token", rx_addr, bytes((0x80, 0x69, address, 0)), 5)
    program.emit(RETURN)
    program.label("receive_ack")
    emit_buffered_receive(program, "host_ack", rx_addr, ACK)
    program.emit(RETURN)
    if set_address_first:
        # A malformed handshake can stop RX before EOP. Let the line return to J before arming again.
        program.label("address_wait_j")
        program.target(branch_pin, "address_wait_j", D_MINUS, 0)
        program.target(branch_pin, "address_wait_j", D_PLUS, 1)
        program.target(jump, "address_status_in")
    program.label("reject")
    program.emit(drive(1, 1, ERROR), HALT)
    return program.assemble(), bytes(preload)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--address", type=int, default=0)
    parser.add_argument("--length", type=int, default=18)
    parser.add_argument("--set-address-first", action="store_true",
                        help="Start at address zero and process SET_ADDRESS before GET_DESCRIPTOR")
    parser.add_argument("--include-configuration", action="store_true",
                        help="Serve both the device and configuration descriptors")
    args = parser.parse_args()
    try:
        words, preload = usb_ls_buffered_get_device_descriptor(
            args.address, args.length, set_address_first=args.set_address_first,
            include_configuration=args.include_configuration)
        print_upload(words, data=preload, extended=True)
    except ValueError as error:
        parser.error(str(error))
