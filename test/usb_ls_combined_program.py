"""Build one low-speed USB upload for a fixed endpoint-zero control sequence."""

from functools import lru_cache

from assembler import Assembler
from uart_program import (
    HALT, branch_bit, branch_eq, call, data_read, data_seek, data_write, drive, jump,
    load_byte, print_upload, sample_in, set_pins, wait_clocks, wait_edge,
)
from usb_ls_descriptor_program import COMPLETE, DEVICE_REQUEST, END, SHIFT_ZERO, _wire_bytes
from usb_ls_program import _crc16
from usb_ls_setup_program import _line_symbols, endpoint_zero_token


ADDRESS = 113
DESCRIPTOR = bytes.fromhex("1201000100000008 1201000100000008 1201")
SHIFT_ONE = 6
CONFIGURATION_REQUEST = bytes.fromhex("8006000200001200")
CONFIGURATION = bytes.fromhex("0902120001010080010904000000ff021000")
SET_CONFIGURATION_REQUEST = bytes((0, 9, CONFIGURATION[5], 0, 0, 0, 0, 0))
GET_CONFIGURATION_REQUEST = bytes.fromhex("8008000000000100")
GET_STATUS_REQUEST = bytes.fromhex("8000000000000200")
GET_INTERFACE_REQUEST = bytes.fromhex("810a000000000100")
SET_INTERFACE_REQUEST = bytes.fromhex("010b000000000000")
GET_INTERFACE_STATUS_REQUEST = bytes.fromhex("8100000000000200")
GET_ENDPOINT_STATUS_REQUEST = bytes.fromhex("8200000000000200")


def _configuration_wire_record(pid, payload):
    """Encode one fixed-profile packet, with a tag for a single trailing symbol."""
    symbols = _line_symbols(bytes((0x80, pid)) + payload + _crc16(payload))[8:]
    tail = len(symbols) % 8
    if tail not in (0, 1):
        raise ValueError("The configuration profile supports at most one trailing symbol")
    body = bytes(
        sum((level == 1) << (7 - bit) for bit, level in enumerate(symbols[start:start + 8]))
        for start in range(0, len(symbols) - tail, 8)
    )
    if any(marker in body for marker in (0, 1, END)):
        raise ValueError("The configuration profile uses a reserved transmitter marker")
    return body + bytes((int(symbols[-1] == 1) if tail else END,))


def usb_ls_address_and_descriptor(*, include_configuration=False, set_configuration=False,
                                  get_configuration=False, get_status=False, get_interface=False,
                                  set_interface=False, get_interface_status=False, get_endpoint_status=False):
    """Build a fixed USB sequence through the selected control request."""
    get_interface_status = get_interface_status or get_endpoint_status
    set_interface = set_interface or get_interface_status
    get_interface = get_interface or set_interface
    get_status = get_status or get_interface
    get_configuration = get_configuration or get_status
    set_configuration = set_configuration or get_configuration
    include_configuration = include_configuration or set_configuration
    program = Assembler()
    emit, label, target = program.emit, program.label, program.target
    references = bytearray()
    sync = _wire_bytes(b"\x80")[0]
    pid_register, expected_register, address_committed = 0, 1, 4
    sync_marker = 3
    interface_phase = 6
    interface_set = 7
    endpoint_status_phase = 5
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

    def patch_packed_record(start, previous, following, next_address, *, allow_pairs, cycle_budget):
        # A single write can reuse the shift register. A pair loads scratch 2/3
        # and calls a shared writer, leaving the second byte in the shift register.
        @lru_cache(None)
        def plan(offset, pointer, shifted, remaining, loaded_pair):
            if remaining is not None and remaining < 0:
                return None
            if offset == len(following):
                return ()
            address = start + offset
            value = following[offset]
            seek = (data_seek(address),) if address != pointer else ()
            load = (load_byte(value),) if shifted != value else ()
            candidates = []

            def consider(words, cycles, consumed, pointer, shifted, pair=loaded_pair):
                budget = None if remaining is None else remaining - cycles
                tail = plan(offset + consumed, pointer, shifted, budget, pair)
                if tail is not None:
                    candidates.append(words + tail)

            single = seek + load + (data_write(),)
            consider(single, len(single), 1, address + 1, value)
            if offset < len(previous) and previous[offset] == value:
                consider((), 0, 1, pointer, shifted)
            if allow_pairs and offset + 1 < len(following):
                second = following[offset + 1]
                pair = 0x890000 | (value << 8) | second
                pair_load = () if loaded_pair == pair else (pair,)
                consider(seek + pair_load + ("write_pair",),
                         len(seek) + len(pair_load) + 6, 2, address + 2, second,
                         pair if set_interface else None)
            return min(candidates, key=len, default=None)

        operations = plan(0, next_address, None, cycle_budget, None)
        if operations is None:
            raise ValueError("USB template rewrite exceeds its cycle budget")
        for operation in operations:
            if operation == "write_pair":
                target(call, operation)
            else:
                emit(operation)

    def patch_record(start, previous, following, next_address=None, *, compact=False, cycle_budget=None):
        if get_status:
            patch_packed_record(start, previous, following, next_address,
                                allow_pairs=compact or cycle_budget is not None, cycle_budget=cycle_budget)
            return
        for offset, value in enumerate(following):
            if offset < len(previous) and value == previous[offset]:
                continue
            address = start + offset
            if address != next_address:
                emit(data_seek(address))
            emit(load_byte(value), data_write())
            next_address = address + 1

    def patch(start, previous, following, next_address=None, *, compact=False, cycle_budget=None):
        patch_record(start, previous, following + bytes((END,)), next_address,
                     compact=compact, cycle_budget=cycle_budget)

    def branch_bus(levels, destination):
        target(lambda pc: 0xD00000 | (levels << 7) | (pc & 0x7F) | ((pc & 0x80) << 2),
               destination)

    def branch_scratch(register, destination):
        target(lambda pc: 0xC80000 | (register << 7) | (pc & 0x7F) | ((pc & 0x80) << 3),
               destination)

    def receive_args(pid, start):
        emit(data_seek(start), receive_pid(pid))

    def receive_pid(pid):
        wire_pid = _wire_bytes(bytes((0x80, pid)))[1]
        # LOAD_PAIR sets scratch 0 to the PID and scratch 1 to SYNC.
        return 0x880000 | (wire_pid << 8) | sync

    def receive(pid, start):
        if (pid, start) in shared_receivers:
            target(call, shared_receivers[(pid, start)])
            return
        if get_interface and pid == 0xC3:
            emit(data_seek(start))
            target(call, "receive_data0")
            return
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
    shared_receivers = {
        (0x2D, token): "receive_setup",
        (0xE1, token): "receive_out",
        (0x4B, status + 1): "receive_status_data",
    } if get_status else {}
    if include_configuration:
        # Protocol zero is a valid vendor-specific choice and lets the final
        # descriptor packet serve directly as both status replies.
        configuration = CONFIGURATION[:-2] + b"\x00\x00" if get_interface_status else CONFIGURATION
        config_chunks = [_configuration_wire_record(pid, configuration[start:end])
                         for pid, start, end in ((0x4B, 0, 8), (0xC3, 8, 16), (0x4B, 16, 18))]
        if any(len(record) > len(references) - descriptor for record in config_chunks):
            raise ValueError("A configuration packet exceeds the shared transmit workspace")
    if get_configuration:
        # Keep the final request templates in the expanded buffer. This saves
        # the instruction slots that would otherwise rewrite the SETUP bytes.
        set_setup_data = store(wire_data(0xC3, SET_CONFIGURATION_REQUEST)[2:])
        get_setup_data = len(references)
        get_request = _configuration_wire_record(0xC3, GET_CONFIGURATION_REQUEST)
        if get_request[-1] != 1:
            raise ValueError("The GET_CONFIGURATION receive profile expects one trailing J")
        # The receiver uses 0 for a trailing J. A stuffed data byte cannot
        # contain eight consecutive K symbols.
        references.extend(get_request[1:-1] + b"\x00")
        get_reply = len(references)
        configuration_reply = _configuration_wire_record(0x4B, bytes((CONFIGURATION[5],)))
        references.extend(configuration_reply)
        if get_status:
            status_reply = _configuration_wire_record(0x4B, b"\x00\x00")
        if get_interface:
            interface_reply = len(references)
            alternate_reply = _configuration_wire_record(0x4B, b"\x00")
            if any(record[-1] == 0 for record in (*config_chunks, configuration_reply, status_reply,
                                                 alternate_reply)):
                raise ValueError("The GET_INTERFACE transmitter only supports a trailing J")
            references.extend(alternate_reply)

    def emit_transmitter():
        drive_j = set_pins(3, enables=3, levels=1)
        drive_k = set_pins(3, enables=3, levels=2)

        label("next_tx_byte")
        emit(data_read())
        target(branch_eq, "transmit_end", END)
        # Seven 13-clock intervals and a 16-clock rollover make 107 clocks per byte.
        if include_configuration:
            if not get_interface:
                target(branch_eq, "partial_k", 0)
            target(branch_eq, "partial_j", 1)
        # The interface profile has one fewer TX branch to account for.
        byte_wait = 9 - int(include_configuration) - int(include_configuration and not get_interface)
        emit(drive(1, byte_wait, SHIFT_ONE) if get_endpoint_status else wait_clocks(byte_wait))
        label("tx_first_bit")
        if get_endpoint_status:
            # Prime the byte marker for one shift. Driving the first USB bit
            # clears the marker output, with the synchronized input still high
            # for that shift and low for the remaining seven.
            bit_j = set_pins(3 | high_feedback, enables=3 | high_feedback, levels=1)
            bit_k = set_pins(3 | high_feedback, enables=3 | high_feedback, levels=2)
            shift_feedback = SHIFT_ONE
        else:
            target(branch_bit, "tx_first_j", 7, 1)
            emit(drive_k)
            target(jump, "tx_first_advance")
            label("tx_first_j")
            emit(drive_j, wait_clocks(1))
            label("tx_first_advance")
            # The first shift inserts a 1 after the seven remaining data bits.
            emit(sample_in(SHIFT_ONE), wait_clocks(9))
            bit_j, bit_k, shift_feedback = drive_j, drive_k, SHIFT_ZERO
        label("send_bit")
        target(branch_bit, "send_j", 7, 1)
        emit(bit_k)
        target(jump, "advance_bit")
        label("send_j")
        emit(bit_j, wait_clocks(1))
        label("advance_bit")
        # Shift in zeros until only the marker remains at bit 7.
        emit(sample_in(shift_feedback))
        target(branch_eq, "next_tx_byte", 0x80)
        emit(wait_clocks(7))
        target(jump, "send_bit")

        if include_configuration:
            # A tag holds one last K or J cell before the common SE0/J sequence.
            if not get_interface:
                label("partial_k")
                emit(wait_clocks(8), drive_k)
                target(jump, "partial_end")
            if not set_interface:
                label("partial_j")
                emit(wait_clocks(8 if get_interface else 7), drive_j)
                label("partial_end")
                emit(wait_clocks(5))
                target(jump, "transmit_end")

        label("transmit_ack")
        emit(data_seek(ack))
        label("transmit")
        emit(drive(1, 31, SHIFT_ONE) if get_endpoint_status else wait_clocks(30), load_byte(sync))
        target(jump, "tx_first_bit")
        if set_interface:
            label("partial_j")
            emit(wait_clocks(8), drive_j, wait_clocks(6))
        label("transmit_end")
        emit(wait_clocks(8), set_pins(3, enables=3, levels=0), wait_clocks(26))
        if get_endpoint_status:
            # D+ is already driven low after SE0. Drive only D- to hold J.
            emit(drive(1, 13, 0))
        else:
            emit(drive_j, wait_clocks(12))
        emit(set_pins(3, enables=0, levels=0))
        label("return")
        emit(0xA40000)

        label("transmit_descriptor")
        emit(data_seek(descriptor))
        target(jump, "transmit")

    if not set_interface:
        target(jump, "main")
        emit_transmitter()

    label("main")
    emit(set_pins(outputs, enables=outputs, levels=high_feedback))
    label("setup")
    receive(0x2D, token)
    receive(0xC3, setup_data)
    target(call, "transmit_ack")
    branch_scratch(address_committed, "send_data" if include_configuration else "descriptor_read")
    target(call, "receive_in")
    emit(data_seek(status))
    target(call, "transmit")
    target(call, "receive_ack")
    # The validated ACK leaves END in the shift register and positions the
    # data pointer at the token template. Switch the address only here.
    emit(0xC00008 | address_committed)
    if include_configuration:
        # The moving flag at bit 3 distinguishes configuration from device.
        # Bit 4 reaches bit 7 after the three acknowledged data packets.
        emit(0x8B0010)
    patch(token, references[token:setup_data], _wire_bytes(endpoint_zero_token(0x69, ADDRESS))[2:],
          next_address=token, compact=True)
    patch(setup_data, references[setup_data:status], wire_data(0xC3, DEVICE_REQUEST)[2:], compact=True)
    target(jump, "setup")

    if include_configuration:
        for index, flag_bit in ((1, 4), (2, 5)):
            # Keep the longer configuration rewrite inline so the receiver
            # can rearm before the next IN token.
            label(f"prepare_packet_{index}")
            target(branch_bit, f"config_packet_{index}", flag_bit, 1)
            patch(descriptor, chunks[index - 1] + bytes((END,)), chunks[index],
                  compact=get_interface_status, cycle_budget=30 if get_interface and not get_interface_status else None)
            target(jump, "send_data")
            label(f"config_packet_{index}")
            patch_record(descriptor, config_chunks[index - 1], config_chunks[index],
                         compact=index == 2 or get_interface_status,
                         cycle_budget=32 if get_interface and index == 1 and not get_interface_status else None)
            if index == 1:
                target(jump, "send_data")

        label("send_data")
        target(call, "receive_in")
        target(call, "transmit_descriptor")
        target(call, "receive_ack")
        # Advance the schedule only after the host accepts this packet.
        emit(0xC00007, sample_in(SHIFT_ZERO), 0xC0000F)
        target(branch_bit, "descriptor_status", 7, 1)
        target(branch_bit, "prepare_packet_2", 6, 1)
        target(jump, "prepare_packet_1")
        label("descriptor_status")
    else:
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
    if include_configuration:
        emit(0xC00007)
        target(branch_bit, "after_configuration_descriptor", 6, 1)
        emit(0x8B0018)
        patch(setup_data, wire_data(0xC3, DEVICE_REQUEST)[2:] + bytes((END,)),
              wire_data(0xC3, CONFIGURATION_REQUEST)[2:], compact=True)
        # The short device reply changed only the prefix of the long template.
        previous = chunks[2] + bytes((END,)) + (chunks[1] + bytes((END,)))[len(chunks[2]) + 1:]
        patch_record(descriptor, previous, config_chunks[0], compact=True)
        target(jump, "setup")
        label("after_configuration_descriptor")
        if set_interface and not get_interface_status:
            # Prepare GET_STATUS as soon as the descriptor workspace is free.
            # Its SETUP template can then be rewritten in a separate gap.
            patch_record(descriptor, config_chunks[-1], status_reply, compact=True)
        if set_configuration:
            if not get_configuration:
                patch(setup_data, wire_data(0xC3, CONFIGURATION_REQUEST)[2:] + bytes((END,)),
                      wire_data(0xC3, SET_CONFIGURATION_REQUEST)[2:])
            label("write_configuration_or_interface")
            receive(0x2D, token)
            receive(0xC3, set_setup_data if get_configuration else setup_data)
            target(call, "transmit_ack")
            # SET_CONFIGURATION has no data stage. The old status template
            # already holds zero-length DATA1 for an IN at the assigned address.
            target(call, "receive_in")
            emit(data_seek(status))
            target(call, "transmit")
            target(call, "receive_ack")
        if get_configuration:
            # Only the SET_CONFIGURATION status ACK reaches this handler.
            label("read_configuration_or_interface")
            receive(0x2D, token)
            receive(0xC3, get_setup_data)
            target(call, "transmit_ack")
            target(call, "receive_in")
            if set_interface:
                emit(data_seek(interface_reply))
                branch_scratch(interface_phase, "send_readback")
                emit(data_seek(get_reply))
                label("send_readback")
            elif get_interface:
                # Receiving IN leaves END in the shift register.
                branch_scratch(interface_phase, "send_interface")
                emit(data_seek(get_reply))
                target(jump, "send_readback")
                label("send_interface")
                emit(data_seek(interface_reply))
                label("send_readback")
            else:
                emit(data_seek(get_reply))
            target(call, "transmit")
            target(call, "receive_ack")
            receive(0xE1, token)
            receive(0x4B, status + 1)
            target(call, "transmit_ack")
            if get_interface:
                # Transmitting ACK also leaves END in the shift register.
                branch_scratch(interface_phase, "after_interface_read" if set_interface else "complete")
        if get_status:
            # Both templates have finished serving their original requests.
            # Reuse them so device status adds no bytes to the upload.
            # The SET_INTERFACE profile already has the status reply in RAM,
            # so the request rewrite can use the clocks reserved for both.
            status_request_budget = 33 if set_interface else (16 if get_interface else None)
            patch(set_setup_data, wire_data(0xC3, SET_CONFIGURATION_REQUEST)[2:] + bytes((END,)),
                  wire_data(0xC3, GET_STATUS_REQUEST)[2:], compact=get_interface_status,
                  cycle_budget=None if get_interface_status else status_request_budget)
            if not set_interface:
                patch_record(descriptor, config_chunks[-1], status_reply,
                             cycle_budget=17 if get_interface else None)
            label("read_device_or_interface_status")
            receive(0x2D, token)
            receive(0xC3, set_setup_data)
            target(call, "transmit_ack")
            target(call, "receive_in")
            target(call, "transmit_descriptor")
            target(call, "receive_ack")
            receive(0xE1, token)
            receive(0x4B, status + 1)
            target(call, "transmit_ack")
            if get_interface_status:
                if get_endpoint_status:
                    branch_scratch(endpoint_status_phase, "complete")
                branch_scratch(interface_set, "prepare_endpoint_status" if get_endpoint_status else "complete")
        if get_interface:
            patch(get_setup_data, references[get_setup_data:get_reply], wire_data(0xC3, GET_INTERFACE_REQUEST)[2:],
                  compact=True)
            # The descriptor sequencer has finished using scratch 6/7.
            emit(0x8B0000 | (END << 8))
            target(jump, "read_configuration_or_interface")
        if set_interface:
            label("after_interface_read")
            branch_scratch(interface_set, "prepare_interface_status" if get_interface_status else "complete")
            patch(set_setup_data, wire_data(0xC3, GET_STATUS_REQUEST)[2:] + bytes((END,)),
                  wire_data(0xC3, SET_INTERFACE_REQUEST)[2:], compact=True)
            # The shared write path reaches readback only after a valid ACK.
            emit(0x8B0000 | (END << 8) | END)
            target(jump, "write_configuration_or_interface")
        if get_interface_status:
            label("prepare_interface_status")
            patch(set_setup_data, wire_data(0xC3, SET_INTERFACE_REQUEST)[2:] + bytes((END,)),
                  wire_data(0xC3, GET_INTERFACE_STATUS_REQUEST)[2:], compact=True)
            target(jump, "read_device_or_interface_status")
        if get_endpoint_status:
            label("prepare_endpoint_status")
            emit(0xC00008 | endpoint_status_phase)
            patch(set_setup_data, wire_data(0xC3, GET_INTERFACE_STATUS_REQUEST)[2:] + bytes((END,)),
                  wire_data(0xC3, GET_ENDPOINT_STATUS_REQUEST)[2:], compact=True)
            target(jump, "read_device_or_interface_status")
    if not set_interface:
        label("complete")
        emit(set_pins(complete, enables=complete, levels=complete), HALT)

    if set_interface:
        emit_transmitter()

    label("receive_in")
    if get_interface_status:
        emit(receive_pid(0x69))
        target(jump, "receive_addressed_token")
    else:
        receive_args(0x69, token)
        target(jump, "receive")
    label("receive_ack")
    receive_args(0xD2, empty_tail)
    label("receive")
    if get_interface:
        # Only the first matched byte selects the PID. The GET_INTERFACE
        # payload contains the same wire byte as SYNC.
        emit(0x890000 | sync)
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
    if get_interface:
        branch_scratch(sync_marker, "expect_pid")
    else:
        target(branch_eq, "expect_pid", sync)
    emit(data_read())
    target(branch_eq, "receive_end", END)
    if get_configuration:
        target(branch_eq, "receive_partial_j", 0)
    label("save_expected")
    emit(0xC00008 | expected_register, wait_clocks(6 if get_configuration else 7))
    target(jump, "sample_byte")
    label("expect_pid")
    if get_interface:
        # Zero represents eight K symbols and cannot occur in stuffed DATA.
        emit(0x890000)
    emit(0xC00000 | pid_register, wait_clocks(2 if get_configuration and not get_interface else 1))
    target(jump, "save_expected")
    if get_configuration:
        # The stuffed GET_CONFIGURATION request has one trailing J cell.
        label("receive_partial_j")
        emit(wait_clocks(9))
        branch_bus(1, "receive_partial_end")
        target(jump, "fail")
        label("receive_partial_end")
        emit(wait_clocks(2))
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

    if get_status:
        if get_interface_status:
            label("receive_setup")
            emit(receive_pid(0x2D))
            target(jump, "receive_addressed_token")
            label("receive_out")
            emit(receive_pid(0xE1))
            label("receive_addressed_token")
            emit(data_seek(token))
            target(jump, "receive")
            label("receive_status_data")
            receive_args(0x4B, status + 1)
            target(jump, "receive")
        else:
            for (pid, start), routine in shared_receivers.items():
                label(routine)
                receive_args(pid, start)
                target(jump, "receive")
        label("write_pair")
        emit(0xC00002, data_write(), 0xC00003, data_write(), 0xA40000)
    if get_interface:
        label("receive_data0")
        emit(0x880000 | (_wire_bytes(b"\x80\xc3")[1] << 8) | sync)
        target(jump, "receive")
    if set_interface:
        # Completion is the final instruction; the engine stops at the end
        # of the loaded program.
        label("complete")
        emit(set_pins(complete, enables=complete, levels=complete))

    return program.assemble(), bytes(references)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configuration", action="store_true", help="Also serve the configuration descriptor.")
    parser.add_argument("--set-configuration", action="store_true",
                        help="Serve both descriptors, then accept SET_CONFIGURATION.")
    parser.add_argument("--get-configuration", action="store_true",
                        help="Serve both descriptors, set configuration, then read it back.")
    parser.add_argument("--get-status", action="store_true",
                        help="Read device status after GET_CONFIGURATION in the same upload.")
    parser.add_argument("--get-interface", action="store_true",
                        help="Read interface 0's alternate setting after device GET_STATUS.")
    parser.add_argument("--set-interface", action="store_true",
                        help="Select interface 0, alternate setting 0, and read it back.")
    parser.add_argument("--get-interface-status", action="store_true",
                        help="Read interface 0 status after SET_INTERFACE and its readback.")
    parser.add_argument("--get-endpoint-status", action="store_true",
                        help="Read endpoint 0 status after interface GET_STATUS.")
    args = parser.parse_args()
    instructions, data = usb_ls_address_and_descriptor(
        include_configuration=args.configuration, set_configuration=args.set_configuration,
        get_configuration=args.get_configuration, get_status=args.get_status, get_interface=args.get_interface,
        set_interface=args.set_interface, get_interface_status=args.get_interface_status,
        get_endpoint_status=args.get_endpoint_status,
    )
    print_upload(instructions, data=data)
