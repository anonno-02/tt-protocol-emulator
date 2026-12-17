"""Build a 60 MHz low-speed USB SETUP responder using framed buffered transfers."""

from argparse import ArgumentParser

from assembler import Assembler
from burst_program import burst_transfer, configure_burst
from uart_program import HALT, branch_eq, data_read, data_seek, drive, jump, print_upload, wait_clocks

D_MINUS, D_PLUS = 0, 1
READY, FRAME_ERROR, TOKEN_OK, ERROR = 4, 5, 6, 7
BIT_CLOCKS = 40
FRAMING = {"nrzi": True, "usb_stuff": True, "usb_frame": True}


def emit_buffered_receive(program, stage, buffer_addr, packet, crc_width=None, *,
                          reject="reject", status_error=None):
    """Receive one framed packet and check each expected byte. None accepts any value."""
    program.emit(data_seek(buffer_addr), burst_transfer(
        len(packet), timed_rx=True, rx_recover=True, usb_crc=crc_width, **FRAMING))
    program.target(branch_eq, stage, 0)
    program.target(jump, status_error or reject)
    program.label(stage)
    for index, value in enumerate(packet):
        program.emit(data_read())
        if value is not None:
            program.target(branch_eq, f"{stage}_byte_{index}", value)
            program.target(jump, reject)
            program.label(f"{stage}_byte_{index}")


def emit_buffered_reply(program, buffer_addr, length, crc_width=None):
    # RX completes inside EOP J. Wait two bit times before taking the bus.
    program.emit(wait_clocks(2 * BIT_CLOCKS), data_seek(buffer_addr),
                 burst_transfer(length, timed_tx=True, usb_crc=crc_width, **FRAMING))


def usb_ls_buffered_setup(address, request):
    """Return words and preload bytes for one endpoint-zero SETUP transaction."""
    if type(address) is not int or not 0 <= address <= 127:
        raise ValueError("USB address must be 0–127")
    if not isinstance(request, bytes) or len(request) != 8:
        raise ValueError("SETUP requires exactly eight request bytes")

    program = Assembler()
    program.emit(*configure_burst(BIT_CLOCKS, clock=D_PLUS, tx=D_MINUS, rx=D_MINUS,
                                  idle_high=True, lsb_first=True), drive(1, 1, READY))
    emit_buffered_receive(program, "token", 2, bytes((0x80, 0x2D, address, 0)), 5, status_error="rx_error")
    program.emit(drive(1, 1, TOKEN_OK))
    emit_buffered_receive(program, "setup_data", 6, bytes((0x80, 0xC3)) + request, 16, status_error="rx_error")
    emit_buffered_reply(program, 0, 2)
    program.emit(HALT)
    program.label("rx_error")
    program.target(branch_eq, "framing_error", 8)
    program.target(jump, "reject")
    program.label("framing_error")
    program.emit(drive(1, 1, FRAME_ERROR))
    program.label("reject")
    program.emit(drive(1, 1, ERROR), HALT)
    return program.assemble(), bytes((0x80, 0xD2))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("address", type=int, help="USB device address in decimal")
    parser.add_argument("request", help="Eight SETUP data bytes in hexadecimal")
    args = parser.parse_args()
    try:
        words, preload = usb_ls_buffered_setup(args.address, bytes.fromhex(args.request))
        print_upload(words, data=preload, extended=True)
    except ValueError as error:
        parser.error(str(error))
