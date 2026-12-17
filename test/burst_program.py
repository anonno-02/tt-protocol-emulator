"""Encode the buffered serial transfer instructions for extended uploads."""


def configure_burst(period, *, clock=0, tx=0, rx=0, idle_high=False,
                    sample_trailing=False, lsb_first=False):
    if period is not None and (type(period) is not int or not 2 <= period <= 4095):
        raise ValueError("Burst period must be 2–4095 clocks")
    if any(type(pin) is not int or not 0 <= pin < 8 for pin in (clock, tx, rx)):
        raise ValueError("Burst pins must be in the range 0–7")
    flags = (idle_high, sample_trailing, lsb_first)
    if any(type(flag) is not bool for flag in flags):
        raise ValueError("Burst edge and bit-order flags must be booleans")
    pins = (clock << 9) | (tx << 6) | (rx << 3) | (idle_high << 2) | (sample_trailing << 1) | lsb_first
    pin_word = 0x8F1000 | pins
    return (pin_word,) if period is None else (0x8F0000 | period, pin_word)


def burst_transfer(length, *, timed_tx=False, external_clock=False, timed_rx=False,
                   nrzi=False, usb_stuff=False, usb_crc=None, rx_recover=False, usb_frame=False):
    if type(length) is not int or not 1 <= length <= 64:
        raise ValueError("Burst length must be 1–64 bytes")
    modes = (timed_tx, external_clock, timed_rx)
    if any(type(mode) is not bool for mode in (*modes, nrzi, usb_stuff, rx_recover, usb_frame)):
        raise ValueError("Burst mode flags must be booleans")
    if sum(modes) > 1:
        raise ValueError("Select at most one burst mode")
    if nrzi and not (timed_tx or timed_rx):
        raise ValueError("NRZI requires timed TX or timed RX")
    if usb_stuff and not nrzi:
        raise ValueError("USB bit stuffing requires NRZI")
    if rx_recover and not (timed_rx and nrzi):
        raise ValueError("Clock recovery requires timed NRZI RX")
    if usb_frame:
        if not usb_stuff or length < 2:
            raise ValueError("USB framing requires bit stuffing, SYNC, and PID")
        if timed_rx and not rx_recover:
            raise ValueError("Framed USB RX requires clock recovery")
    if usb_crc is not None:
        if type(usb_crc) is not int or usb_crc not in (5, 16):
            raise ValueError("Select USB CRC width 5 or 16")
        if not usb_stuff:
            raise ValueError("USB CRC requires USB bit stuffing and NRZI")
        if usb_crc == 5 and length != 4:
            raise ValueError("CRC5 requires four buffer bytes for SYNC, PID, and the token")
        if usb_crc == 16 and length < 2:
            raise ValueError("CRC16 requires at least SYNC and PID")
    opcode = {None: 0x8F2000, 5: 0x8F3000, 16: 0x8F4000}[usb_crc]
    if usb_frame:
        opcode += 0x3000
    return (opcode | (rx_recover << 11) | (usb_stuff << 10) | (nrzi << 9) | (timed_rx << 8) |
            (external_clock << 7) | (timed_tx << 6) | (length - 1))
