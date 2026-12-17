"""Encode the buffered serial transfer instructions for extended uploads."""


def configure_burst(period, *, clock=0, tx, rx=0, idle_high=False,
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


def burst_transfer(length, *, timed_tx=False, external_clock=False):
    if type(length) is not int or not 1 <= length <= 64:
        raise ValueError("Burst length must be 1–64 bytes")
    if type(timed_tx) is not bool or type(external_clock) is not bool:
        raise ValueError("Burst mode flags must be booleans")
    if timed_tx and external_clock:
        raise ValueError("External clock and timed TX are mutually exclusive")
    return 0x8F2000 | (external_clock << 7) | (timed_tx << 6) | (length - 1)
