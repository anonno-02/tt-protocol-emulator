"""Check H7 ECO targets and find common free sites in two pre-insertion DEFs."""

import argparse
import json
import os
from pathlib import Path
import re
import runpy

hardening = runpy.run_path(str(Path(__file__).with_name("prepare-hardening.py")))
MACRO = hardening["MACRO"]
BUFFER = "sg13cmos5l_buf_8"
# A placement-dependent fanout instance can be renamed or repurposed.
# Require the original output net and a known load before reusing its repair.
DRIVERS = {
    "_20046_/Y": ("_12798_", "_28690_ B"),
    "fanout784/X": ("net784", "_25723_ A"),
    "_17816_/X": ("_10600_", "_31873_ B1"),
}


def nm(value):
    return round(float(value) * 1000)


def one(directory, pattern):
    path, = directory.glob(pattern)
    return path


def read_sizes(lef):
    return {cell: (nm(w), nm(h)) for cell, w, h in re.findall(
        r"^MACRO (\S+)\s+.*?SIZE ([\d.]+) BY ([\d.]+)\s*;", lef, re.M | re.S)}


def check_power(text, macros, lef):
    pins = {"VPWR": ("VDD!", "VDDARRAY!"), "VGND": ("VSS!",)}
    columns = {}
    for pin in (*pins["VPWR"], *pins["VGND"]):
        body = lef.split("  PIN " + pin + "\n")[1].split("  END " + pin)[0]
        columns[pin] = [(nm(a), nm(b)) for a, b in re.findall(
            r"RECT ([\d.]+) [\d.]+ ([\d.]+) [\d.]+ ;", body)]
    special = text.split("SPECIALNETS 2 ;")[1].split("END SPECIALNETS")[0]
    stripes = {}
    for net in pins:
        block = special.split("    - " + net + " ")[1].split("\n    - ")[0]
        stripes[net] = [(int(x)-int(w)//2, int(x)+int(w)//2, int(y), int(top))
                        for w, x, y, top in re.findall(
                            r"Metal4 (\d+) \+ SHAPE STRIPE \( (\d+) (\d+) \) \( \2 (\d+) \)", block)]
    for name, (x, y, _) in macros.items():
        for net, required in pins.items():
            hits = [(a, b, lo, hi) for a, b, lo, hi in stripes[net] if a < x+416640 and b > x]
            found = set()
            for a, b, lo, hi in hits:
                match = {p for p, spans in columns.items() if any(x+l <= a and b <= x+r for l, r in spans)}
                if not match or not match.issubset(required) or lo > y or hi < y+118780:
                    raise ValueError(f"{name} has a misaligned {net} stripe at {a}")
                found.update(match)
            if len(hits) != 19 or found != set(required):
                raise ValueError(f"{name} has unexpected {net} coverage")
    gap = min(max(a-d, c-b) for a, b, *_ in stripes["VPWR"] for c, d, *_ in stripes["VGND"])
    if gap < 2340:
        raise ValueError(f"Reduced opposite-rail gap of {gap} nm")
    return gap / 1000


def snapshot(text, sizes, macros, targets, drivers):
    if "UNITS DISTANCE MICRONS 1000 ;" not in text:
        raise ValueError("Unexpected DEF units")
    # One bit per 0.48 um site. Only full legal rows can contribute free space.
    free = {}
    for x, y, count in re.findall(r"^ROW \S+ CoreSite (\d+) (\d+) \S+ DO (\d+) BY 1 STEP 480 0 ;", text, re.M):
        free[int(y)] = free.get(int(y), 0) | (((1 << int(count)) - 1) << (int(x)//480))
    components = text.split("COMPONENTS ")[1].split("END COMPONENTS")[0]
    entries = re.findall(r"^    - (\S+) (\S+) .*?\+ (PLACED|FIXED) \( (\d+) (\d+) \) (\S+)", components, re.M)
    if len(entries) != int(components.split()[0]) or not free:
        raise ValueError("Incomplete DEF placement")
    actual, driver_positions = {}, {}
    driver_names = {t.split("/")[0] for t in drivers}
    for name, cell, status, x, y, orient in entries:
        x, y = int(x), int(y)
        if cell == MACRO and status == "FIXED":
            actual[name] = (x, y, orient)
            continue
        width, height = sizes[cell]
        if height != 3780 or width % 480 or x % 480 or y not in free:
            raise ValueError(f"Unsupported placement at {name}")
        free[y] &= ~(((1 << (width//480)) - 1) << (x//480))
        if name in driver_names:
            driver_positions[name] = (x, y)
    if actual != macros:
        raise ValueError(f"Unexpected SRAM locations {actual}")
    nets = text.split("END SPECIALNETS")[1].split("END NETS")[0]
    terminals = set(re.findall(r"\( (\S+) (\S+) \)", nets))
    missing = [t for t in targets if tuple(t.split("/")) not in terminals]
    if missing:
        raise ValueError(f"Missing ECO terminals {missing}")
    for target, (net, load) in drivers.items():
        _, marker, body = nets.partition("    - " + net + " ")
        segment = body.split(";")[0] if marker else ""
        if f"( {target.replace('/', ' ')} )" not in segment or f"( {load} )" not in segment:
            raise ValueError(f"Re-evaluate driver {target} on {net}")
    return free, driver_positions


def place(snapshots, seeds, width):
    first, second = snapshots
    free = {y: bits & second[0].get(y, 0) for y, bits in first[0].items()}
    mask = (1 << (width//480)) - 1
    sites, pending = {}, {}

    def available(x, y):
        return x >= 0 and x % 480 == 0 and (free.get(y, 0) >> (x//480)) & mask == mask

    def reserve(target, x, y):
        sites[target] = [x/1000, y/1000]
        free[y] &= ~(mask << (x//480))

    # Reserve all unchanged legal origins before finding replacements.
    for target, (sx, sy) in seeds.items():
        x, y = nm(sx), nm(sy)
        if target.split("/")[0] in first[1]:
            px, py = first[1][target.split("/")[0]]
            if abs(x-px) + abs(y-py) > 30000:
                x, y = px, py
        if available(x, y):
            reserve(target, x, y)
        else:
            pending[target] = (x, y)
    for target, (x, y) in pending.items():
        # The prior routed build needed up to 11 rows of displacement.
        # Stay on the signal side of each macro and within 12 rows and 45 um horizontally.
        def nearby(b):
            if abs(b-y) > 12*3780:
                return False
            if target.split("/")[0] in first[1]:
                return True
            if target.startswith("waveform_recorder."):
                return 470000 <= b <= 514080
            return 136080 <= b <= 181440

        options = ((abs(a-x)+abs(b-y), a, b)
                   for b in free if nearby(b)
                   for a in range(x-93*480, x+94*480, 480) if available(a, b))
        best = min(options, default=None)
        if best:
            reserve(target, *best[1:])
    return sites


def audit(root, layout, cell_lef=None, macro_lef=None):
    config = json.loads((root / "resolved.json").read_text())
    if abs(float(config["CLOCK_PERIOD"]) - 1000/60) > 1e-5 or config.get("INSERT_ECO_BUFFERS"):
        raise ValueError("Expected a 60 MHz diagnostic without ECO insertion")
    sizes = read_sizes((cell_lef or Path(config["CELL_LEFS"][0])).read_text())
    lef = (macro_lef or Path(config["MACROS"][MACRO]["lef"][0])).read_text()
    if sizes[BUFFER] != (6240, 3780) or read_sizes(lef)[MACRO] != (416640, 118780):
        raise ValueError("Unexpected PDK dimensions")
    x = nm(hardening["TRACE_X"][layout])
    macros = {"engine.imem": (3360, 3780, "FS"), "engine_b.imem": (677760, 3780, "FS"),
              "event_recorder.memory": (x, 3780, "FS"), "waveform_recorder.memory": (x, 529200, "N")}
    seeds = hardening["buffer_seeds"](layout)
    sta = one(root, "*-openroad-stamidpnr-3")
    state = json.loads((sta / "state_out.json").read_text())
    stages = [one(root, "*-openroad-globalrouting"), one(root, "*-openroad-resizertimingpostgrt")]
    if Path(state["def"]).parent.name != stages[-1].name:
        raise ValueError("Final STA used an unexpected DEF")
    drivers = DRIVERS.copy()
    if layout == "right-edge":
        del drivers["fanout784/X"]
        drivers["fanout788/X"] = ("net788", "_25723_ A")
    snapshots, gaps = [], []
    for stage in stages:
        data = one(stage, "tt_um_top_ggly_frvr.def").read_text()
        snapshots.append(snapshot(data, sizes, macros, seeds, drivers))
        gaps.append(check_power(data, macros, lef))
    sites = place(snapshots, seeds, sizes[BUFFER][0])
    log = (stages[-1] / "openroad-resizertimingpostgrt.log").read_text()
    overflow = re.findall(r"^Total\s+\d+\s+\d+\s+[\d.]+%\s+(\d+)\s*/\s*(\d+)\s*/\s*(\d+)", log, re.M)[-1]
    metrics = state["metrics"]
    typical = {k: metrics["timing__" + k + "__corner:nom_typ_1p20V_25C"]
               for k in ("setup__ws", "hold__ws", "setup__tns", "hold__tns")}
    checks = (sta / "checks.rpt").read_text()
    slew = checks.split("\nmax slew\n")[-1].split("\nmax fanout\n")[0] if "\nmax slew\n" in checks else ""
    violations = [line.split()[0] for line in slew.splitlines() if "(VIOLATED)" in line]
    measured = re.findall(r"^(\S+) \^ [\d.:]+ v [\d.:]+$", (sta / "sram-input-slew.rpt").read_text(), re.M)
    inputs = ["WEN", "MEN", "REN", "CLK"] + [f"DIN[{i}]" for i in range(32)] + [
        f"ADDR[{i}]" for i in range(8)]
    expected = {f"{name}/A_{pin}" for name in macros for pin in inputs}
    electrical = {key: metrics[f"design__max_{key}_violation__count__corner:nom_typ_1p20V_25C"]
                  for key in ("slew", "cap", "fanout")}
    blockers = []
    if set(measured) != expected or len(measured) != len(expected):
        blockers.append("Incomplete SRAM input slew inventory")
    if metrics["design__violations"] or any(map(int, overflow)) or min(typical.values()) < 0:
        blockers.append("Review placement, routing overflow and typical timing")
    if len(violations) != electrical["slew"]:
        blockers.append("Incomplete slew violation report")
    if set(violations) - sites.keys():
        blockers.append("Uncovered slew violations")
    if sites.keys() != seeds.keys() or len(sites) != 75:
        blockers.append("No common free site for every target")
    return dict(layout=layout, clock_mhz=60, ready=not blockers, blockers=blockers,
                sha=os.environ.get("GITHUB_SHA"), repository=os.environ.get("GITHUB_REPOSITORY"),
                ref=os.environ.get("GITHUB_REF"), run_id=os.environ.get("GITHUB_RUN_ID"),
                typical_ns=typical, overflow=overflow, min_rail_gap_um=min(gaps), electrical=electrical,
                slew_violations=violations, measured_inputs=len(measured), seeds=seeds, sites=sites)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--layout", choices=hardening["TRACE_X"], required=True)
    parser.add_argument("--cell-lef", type=Path)
    parser.add_argument("--macro-lef", type=Path)
    args = parser.parse_args()
    result = audit(**vars(args))
    (args.root / "buffer-audit.json").write_text(json.dumps(result, indent=2) + "\n")
    lines = [f"### {args.layout} placement review for run {result['run_id']}",
             f"Common free sites **{len(result['sites'])}/75** across both DEFs. "
             f"Measured {result['measured_inputs']} SRAM inputs. "
             f"Minimum opposite rail gap {result['min_rail_gap_um']} um.",
             f"Typical timing in ns `{result['typical_ns']}`. Overflow `{result['overflow']}`.",
             f"Typical violations `{result['electrical']}`. Slew targets `{result['slew_violations']}`.",
             "Review these sites before a separate full run. No ECO buffers were inserted.",
             "| Target | Seed (um) | Proposed (um) |", "|---|---|---|"]
    for target, xy in result["seeds"].items():
        lines.append(f"| `{target}` | {xy} | {result['sites'].get(target, 'BLOCKED')} |")
    if result["blockers"]:
        lines.extend(["", "**Blocked**", *("- " + issue for issue in result["blockers"])])
    summary = "\n\n".join(lines[:5]) + "\n\n" + "\n".join(lines[5:]) + "\n"
    print(summary)
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
            stream.write(summary)
    if not result["ready"]:
        raise SystemExit("Placement review blocked. Inspect buffer-audit.json and the diagnostic logs.")
