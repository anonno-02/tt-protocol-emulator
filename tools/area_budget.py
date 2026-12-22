"""Reproduce the Vicarius V1.0 area screen from V0.5 post-route measurements."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile


# Square micrometres, rounded as reported in STAPostPNR state_out.json.
CORE = 1_208_170
LANE = 141_474  # All standard cells, including a loader, CTS and repairs.
SRAM = 49_488.5
CASES = ((2, "none"), (2, "events"), (2, "waveform"), (2, "dual"),
         (3, "none"), (3, "events"), (3, "dual"), (4, "none"), (4, "events"), (5, "none"))
STANDARD = dict(reserve=20_000, monitor=60_000, events=10_000, waveform=26_000,
                blocked=440 * 150, growth=15, density=60)
ADVERSE = dict(reserve=40_000, monitor=80_000, events=20_000, waveform=40_000,
               blocked=72_000, growth=20, density=60)


def check_baseline(path):
    """Accept the run archive, a report subset, or an extracted STA state."""
    if path.suffix == ".zip":
        with ZipFile(path) as archive:
            state, = [name for name in archive.namelist()
                      if name.endswith("-openroad-stapostpnr/state_out.json")]
            metrics = json.loads(archive.read(state))["metrics"]
    else:
        metrics = json.loads(path.read_text(encoding="utf-8"))["metrics"]
    expected = {
        "design__core__area": CORE,
        "design__instance__area__stdcell": LANE,
        "design__instance__area__macros": SRAM,
        "design__instance__count__macros": 1,
        "design__instance__count__stdcell": 9167,
    }
    for key, value in expected.items():
        if metrics[key] != value:
            raise ValueError(f"V0.5 {key} expected {value}, got {metrics[key]}")
    print("V0.5 core, cell and SRAM measurements match the report.")


def budget(engines, trace, *, reserve, events, waveform, blocked, growth, density, monitor):
    """Return core use, row use, stressed row use and remaining stressed area."""
    banks = {"none": (), "events": (events,), "waveform": (waveform,),
             "dual": (events, waveform)}[trace]
    macros = engines + len(banks)
    cells = engines * LANE + reserve + monitor + sum(banks)
    rows = CORE - macros * blocked
    if rows <= 0:
        raise ValueError("Macro keep-outs leave no standard-cell rows")
    stressed = cells * (1 + growth / 100)
    return (100 * (cells + macros * SRAM) / CORE,
            100 * cells / rows, 100 * stressed / rows,
            rows * density / 100 - stressed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="V0.5 STA state JSON or report ZIP")
    parser.add_argument("--adverse", action="store_true", help="use higher overhead before overrides")
    parser.add_argument("--reserve", type=float, help="shared controls in um^2")
    parser.add_argument("--monitor", type=float,
                        help="event logic in um^2 (use 0 for the replication-only comparison)")
    parser.add_argument("--peripheral", type=float, help="set both controller allowances equally")
    parser.add_argument("--events", type=float, help="event recorder controls in um^2")
    parser.add_argument("--waveform", type=float, help="waveform recorder controls in um^2")
    parser.add_argument("--blocked", type=float, help="row area lost per SRAM in um^2")
    parser.add_argument("--growth", type=float, help="additional standard-cell area in percent")
    parser.add_argument("--density", type=float, help="planning limit as percent of available rows")
    options = parser.parse_args()
    args = (ADVERSE if options.adverse else STANDARD).copy()
    if options.peripheral is not None:
        if options.events is not None or options.waveform is not None:
            parser.error("choose --peripheral or individual recorder controls")
        args.update(events=options.peripheral, waveform=options.peripheral)
    args.update({k: v for k, v in vars(options).items() if k in args and v is not None})
    if not all(0 <= value < float("inf") for value in args.values()):
        parser.error("parameters must be finite and nonnegative")
    if not 0 < args["density"] <= 100 or args["blocked"] < SRAM:
        parser.error("density must be in (0, 100] and blocked area must cover the SRAM")
    if options.baseline:
        check_baseline(options.baseline)
    print("Inputs", args)
    print("Engines  Trace     Core %  Row %  Stress row %  Stress headroom (um^2)")
    for engines, trace in CASES:
        try:
            core, rows, stress, headroom = budget(engines, trace, **args)
        except ValueError as exc:
            print(f"{engines:7}  {trace:8}  {exc}")
            continue
        print(f"{engines:7}  {trace:8}  {core:6.1f}  {rows:5.1f}  {stress:12.1f}  {headroom:22,.0f}")


if __name__ == "__main__":
    main()
