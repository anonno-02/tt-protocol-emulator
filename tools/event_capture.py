"""Decode a Vicarius version-5 capture and replay timing windows offline."""

import argparse
import csv
from dataclasses import dataclass
from pathlib import Path

from event_model import Window, decode, evaluate


@dataclass(frozen=True)
class EventCapture:
    enabled: bool
    full: bool
    lost: bool
    range_exhausted: bool
    end: int
    records: tuple[int, ...]

    @classmethod
    def from_words(cls, words):
        words = tuple(words)
        if len(words) < 2 or any(type(word) is not int or not 0 <= word <= 0xFFFFFFFF for word in words):
            raise ValueError("Expected 32-bit header, end cycle and event words")
        header, end, *records = words
        count, flags = header >> 16, (header >> 8) & 255
        enabled, full, lost, exhausted = (bool(flags & (1 << bit)) for bit in range(4))
        if (header & 255 != 1 or flags & 0xF0 or count > 256 or count != len(records)
                or full != (count == 256) or (lost and not full)
                or (exhausted and end != 0xFFFFFFFF)
                or (not enabled and (count or end or flags))):
            raise ValueError("Invalid capture header")
        cycle = 0
        for index, word in enumerate(records):
            delta, tags = word >> 16, word & 0xFFFF
            if (not tags and delta != 0xFFFF) or (index and delta == 0):
                raise ValueError("Invalid event delta")
            cycle += delta
        if cycle > end or (not lost and enabled and end - cycle >= 0xFFFF):
            raise ValueError("Event timeline exceeds or omits recorded intervals")
        return cls(enabled, full, lost, exhausted, end, tuple(records))

    @property
    def replay_end(self):
        return sum(word >> 16 for word in self.records) if self.lost else self.end

    @property
    def events(self):
        return tuple(decode(self.records))

    def replay(self, rule):
        if not self.enabled:
            raise ValueError("Event capture is disabled")
        return evaluate(rule, self.events, self.replay_end)

    def write_csv(self, destination, clock_hz=60_000_000):
        if clock_hz <= 0:
            raise ValueError("Clock frequency must be positive")
        with open(destination, "w", newline="", encoding="utf8") as out:
            writer = csv.writer(out)
            writer.writerow(("cycle", "time_ps", "tags_a", "tags_b"))
            for cycle, tags in self.events:
                time_ps = (cycle * 10**12 + clock_hz // 2) // clock_hz
                writer.writerow((cycle, time_ps, f"{tags & 255:02X}", f"{tags >> 8:02X}"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="Hexadecimal 32-bit words from the board")
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--clock-hz", type=int, default=60_000_000)
    parser.add_argument("--rule", nargs=4, action="append", type=lambda value: int(value, 0),
                        metavar=("START_MASK", "STOP_MASK", "MIN", "MAX"))
    args = parser.parse_args()
    try:
        capture = EventCapture.from_words(int(word, 16) for word in args.capture.read_text().split())
        capture.write_csv(args.csv, args.clock_hz)
        print(f"{len(capture.records)} records; {len(capture.events)} events; enabled={capture.enabled}; "
              f"full={capture.full}; lost={capture.lost}; range={capture.range_exhausted}; "
              f"end={capture.end}; complete replay through {capture.replay_end}")
        for fields in args.rule or []:
            results, overlap = capture.replay(Window(*fields))
            for result in results:
                print(f"{result.status}: start={result.start} decision={result.decision} visible={result.visible}")
            print(f"Overlap={overlap}")
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
