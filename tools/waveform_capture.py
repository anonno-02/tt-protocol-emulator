"""Decode chronological Vicarius waveform readback and export a VCD."""
import argparse
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class WaveformCapture:
    flags: int
    end: int
    trigger: int
    first: int
    oldest: int
    pre: int
    divider: int
    cause: int
    words: tuple[int, ...]

    @classmethod
    def from_words(cls, words):
        words = tuple(words)
        if len(words) < 5 or any(type(w) is not int or not 0 <= w <= 0xFFFFFFFF for w in words):
            raise ValueError("Expected five header words and 32-bit samples")
        header, end, trigger, first, cfg, *samples = words
        count, flags = header >> 16, (header >> 8) & 255
        oldest, pre = cfg & 255, (cfg >> 8) & 255
        divider, cause = ((cfg >> 16) & 1023) + 1, (cfg >> 26) & 15
        enabled, triggered, marked, exhausted, truncated, wrapped, full = (
            bool(flags & (1 << i)) for i in range(7))
        if (header & 255 != 2 or flags & 128 or cfg >> 30 or count != len(samples)
                or count > 256 or full != (count == 256)
                or triggered != bool(cause) or (marked and not triggered)
                or (not triggered and trigger) or trigger > end
                or (exhausted and end != 0xFFFFFFFF)
                or (not enabled and (count or end or trigger or first or flags))
                or (not count and first) or (count and first + (count-1)*divider > end)
                or first % divider or (not triggered and count > pre)
                or any(w >> 29 for w in samples)):
            raise ValueError("Invalid waveform header or sample interval")
        markers = [i for i,w in enumerate(samples) if w & (1 << 28)]
        if len(markers) != int(marked):
            raise ValueError("Invalid trigger sample count")
        if marked:
            index = markers[0]
            sample_cycle = first + index*divider
            if not trigger <= sample_cycle < trigger + divider or index > pre:
                raise ValueError("Trigger sample is misaligned")
            if not truncated and (index != pre or count != 256):
                raise ValueError("Incomplete capture lacks truncation flag")
        elif triggered and not truncated:
            raise ValueError("Trigger without sample requires truncation flag")
        return cls(flags, end, trigger, first, oldest, pre, divider, cause, tuple(samples))

    @property
    def samples(self):
        return tuple((self.first + i*self.divider, word) for i,word in enumerate(self.words))

    def write_vcd(self, destination, clock_hz=60_000_000):
        if clock_hz <= 0:
            raise ValueError("Clock frequency must be positive")
        signals = (("inputs", 8, "i"), ("outputs", 8, "o"), ("output_enable", 8, "e"),
                   ("rule_a", 2, "a"), ("rule_b", 2, "b"), ("trigger_sample", 1, "s"),
                   ("triggered", 1, "t"), ("trigger_cause", 4, "c"))
        def timestamp(cycle):
            return (cycle * 10**12 + clock_hz//2) // clock_hz
        sample_by_cycle = dict(self.samples)
        cycles = set(sample_by_cycle)
        if self.flags & 2:
            cycles.add(self.trigger)
        cycles.add(self.end)
        with open(destination, "w", encoding="ascii", newline="\n") as out:
            out.write("$timescale 1ps $end\n$scope module vicarius $end\n")
            out.write(f"$comment flags={self.flags:02x} retained={len(self.words)} divider={self.divider} $end\n")
            for name,width,ident in signals:
                out.write(f"$var wire {width} {ident} {name} $end\n")
            out.write("$upscope $end\n$enddefinitions $end\n#0\n$dumpvars\n")
            for name,width,ident in signals:
                if ident == "t":
                    out.write("0t\n")
                elif ident == "c":
                    out.write("b0000 c\n")
                else:
                    out.write(f"b{'x'*width} {ident}\n" if width > 1 else f"x{ident}\n")
            out.write("$end\n")
            for cycle in sorted(cycles):
                out.write(f"#{timestamp(cycle)}\n")
                if self.flags & 2 and cycle == self.trigger:
                    out.write(f"1t\nb{self.cause:04b} c\n")
                if cycle in sample_by_cycle:
                    w = sample_by_cycle[cycle]
                    for value,width,ident in ((w&255,8,"i"), ((w>>8)&255,8,"o"),
                                              ((w>>16)&255,8,"e"), ((w>>24)&3,2,"a"),
                                              ((w>>26)&3,2,"b")):
                        out.write(f"b{value:0{width}b} {ident}\n")
                    out.write(f"{(w>>28)&1}s\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--vcd", required=True, type=Path)
    parser.add_argument("--clock-hz", type=int, default=60_000_000)
    args = parser.parse_args()
    try:
        capture = WaveformCapture.from_words(int(word,16) for word in args.capture.read_text().split())
        capture.write_vcd(args.vcd, args.clock_hz)
        print(f"{len(capture.words)} samples, divider={capture.divider}, first={capture.first}, "
              f"trigger={capture.trigger}, cause={capture.cause:04b}, end={capture.end}, flags={capture.flags:02x}")
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
