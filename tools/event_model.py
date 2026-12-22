"""Vicarius V1.0 design study. Inputs are instruction events, not simulated RTL."""

from dataclasses import dataclass

MAX_WAIT = (1 << 24) - 1
MAX_DELTA = 0xFFFF
FEEDBACK_CYCLES = 4  # Architectural target, subject to timing verification.


def marked(word, tag):
    """Pack an 8-bit event mask beside an unchanged V0.5 instruction."""
    if not 0 <= word < 1 << 24 or not 0 <= tag <= 255:
        raise ValueError("Expected a 24-bit instruction and an 8-bit tag")
    return tag << 24 | word


@dataclass(frozen=True)
class Window:
    start: int
    stop: int
    minimum: int
    maximum: int

    def __post_init__(self):
        if not (0 < self.start <= 0xFFFF and 0 < self.stop <= 0xFFFF):
            raise ValueError("Both event masks must be nonempty and fit 16 bits")
        if not 0 <= self.minimum <= self.maximum <= MAX_WAIT:
            raise ValueError("Invalid 24-bit time window")


@dataclass(frozen=True)
class Result:
    start: int
    decision: int
    status: str

    @property
    def visible(self):
        return self.decision + FEEDBACK_CYCLES


def evaluate(rule, events, end):
    """Evaluate one monitor up to and including end. One merged mask per cycle."""
    pending = None
    overlap = False
    results = []
    previous = -1
    for cycle, mask in events:
        if not previous < cycle <= end or not 0 < mask <= 0xFFFF:
            raise ValueError("Expected ordered, nonzero 16-bit events within the capture")
        previous = cycle
        if pending is not None and cycle > pending + rule.maximum:
            expiry = pending + rule.maximum + 1
            results.append(Result(pending, expiry, "timeout"))
            pending = None
            if cycle == expiry:  # Only one state transition on the expiry edge.
                overlap |= bool(mask & rule.start)
                continue
        if mask & rule.start:
            if pending is None:
                pending = cycle
            else:
                overlap = True
        if pending is not None and mask & rule.stop:
            status = "early" if cycle - pending < rule.minimum else "pass"
            results.append(Result(pending, cycle, status))
            pending = None
    if pending is not None and end > pending + rule.maximum:
        results.append(Result(pending, pending + rule.maximum + 1, "timeout"))
    return results, overlap


def capture(events, end, capacity=256):
    """Encode [delta:16 | B:8 | A:8]. Fill long gaps with empty records."""
    if end < 0 or not 1 <= capacity <= 256:
        raise ValueError("Invalid capture limits")
    words = []
    last = 0
    previous = -1
    for cycle, mask in events:
        if not previous < cycle <= end or not 0 < mask <= 0xFFFF:
            raise ValueError("Merge simultaneous tags before capture")
        previous = cycle
        while cycle - last > MAX_DELTA:
            if len(words) == capacity:
                return words, True
            words.append(MAX_DELTA << 16)
            last += MAX_DELTA
        if len(words) == capacity:
            return words, True
        words.append((cycle - last) << 16 | mask)
        last = cycle
    while end - last >= MAX_DELTA:
        if len(words) == capacity:
            return words, True
        words.append(MAX_DELTA << 16)
        last += MAX_DELTA
    return words, False


def decode(words):
    cycle = 0
    for word in words:
        cycle += word >> 16
        if word & 0xFFFF:
            yield cycle, word & 0xFFFF


if __name__ == "__main__":
    # Synthetic SPI success on A and DHT request qualification on B.
    window = Window(0x0001, 0x0100, 60_000, 120_000)
    for gap in (59_999, 60_000, 120_000, 120_001, None):
        events = [(0, 1)] + ([] if gap is None else [(gap, 0x0100)])
        end = 120_005
        records, overflow = capture(events, end)
        results, overlap = evaluate(window, decode(records), end)
        print(f"gap={str(gap):>6}  {results[0].status:7}  "
              f"visible={results[0].visible:6}  records={len(records)}  "
              f"overflow={overflow}  overlap={overlap}")
