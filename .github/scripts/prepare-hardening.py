"""Configure a disposable Tiny Tapeout checkout for a timing or SRAM experiment."""

import argparse
import json
import os
from pathlib import Path
import re
from urllib.request import urlretrieve


EXAMPLE = ("https://raw.githubusercontent.com/TinyTapeout/ttihp-cmos5l-sram-example/"
           "15ac9bc8560384d1ca7b24e5df0b7b82357d98db")
MACRO = "RM_IHPSG13_1P_256x32_c2_bm_bist"
# Legal row sites just above the SRAM's Metal2 input pins on the 8x4 floorplan.
# Put the strong output stage near the load, after CTS has inserted hold delays.
SRAM_INPUT_BUFFER_SITES = {
    "A_DIN[20]": [289.92, 139.86],
    "A_DIN[21]": [300.96, 139.86],
    "A_DIN[22]": [312.00, 139.86],
    "A_DIN[23]": [323.52, 139.86],
    "A_WEN": [206.88, 147.42],
}
# Keep the second macro on the same Metal4 stripe phase and legal row grid.
# The 674.4 um separation is 15 stripe pitches and 1,405 cell sites.
# Both sets fit the H3 global-route placement. Recheck after adding recorders.
SRAM_X_OFFSETS = {"engine.imem": 0.0, "engine_b.imem": 674.4}
# H3 nominal global-route STA identified these four address inputs on lane A.
# Sites were checked against the matching PDK LEF and H3 placement DEF.
# Later recorder placements and all-corner slew still require qualification.
H3_ADDRESS_BUFFER_SITES = {
    "A_ADDR[3]": [208.80, 139.86],
    "A_ADDR[5]": [215.04, 139.86],
    "A_ADDR[6]": [190.08, 139.86],
    "A_ADDR[7]": [191.04, 143.64],
}


# The H6 60 MHz placement was audited against both global-route DEF snapshots.
# Include the 17 measured violations and 24 additional slow-corner-margin targets,
# as well as the 14 earlier repairs. These are absolute tile coordinates.
H7_BUFFER_SITES = {
    "engine.imem/A_ADDR[2]": [205.44, 136.08],
    "engine.imem/A_ADDR[3]": [208.80, 139.86],
    "engine.imem/A_ADDR[5]": [211.68, 136.08],
    "engine.imem/A_ADDR[6]": [190.08, 139.86],
    "engine.imem/A_ADDR[7]": [191.04, 143.64],
    "engine.imem/A_DIN[10]": [113.76, 136.08],
    "engine.imem/A_DIN[11]": [124.80, 136.08],
    "engine.imem/A_DIN[12]": [135.84, 136.08],
    "engine.imem/A_DIN[13]": [145.92, 136.08],
    "engine.imem/A_DIN[14]": [158.40, 136.08],
    "engine.imem/A_DIN[15]": [168.48, 136.08],
    "engine.imem/A_DIN[16]": [242.40, 136.08],
    "engine.imem/A_DIN[17]": [253.44, 136.08],
    "engine.imem/A_DIN[18]": [264.96, 136.08],
    "engine.imem/A_DIN[19]": [276.00, 136.08],
    "engine.imem/A_DIN[20]": [289.92, 139.86],
    "engine.imem/A_DIN[21]": [300.96, 139.86],
    "engine.imem/A_DIN[22]": [312.00, 139.86],
    "engine.imem/A_DIN[23]": [323.52, 139.86],
    "engine.imem/A_DIN[24]": [332.16, 136.08],
    "engine.imem/A_DIN[25]": [343.68, 136.08],
    "engine.imem/A_DIN[26]": [354.72, 136.08],
    "engine.imem/A_DIN[27]": [366.24, 136.08],
    "engine.imem/A_DIN[28]": [377.28, 136.08],
    "engine.imem/A_DIN[29]": [388.32, 136.08],
    "engine.imem/A_DIN[30]": [399.84, 136.08],
    "engine.imem/A_DIN[31]": [410.88, 136.08],
    "engine.imem/A_DIN[8]": [89.76, 136.08],
    "engine.imem/A_DIN[9]": [101.28, 136.08],
    "engine.imem/A_WEN": [206.88, 147.42],
    "engine_b.imem/A_DIN[10]": [788.16, 136.08],
    "engine_b.imem/A_DIN[11]": [799.20, 136.08],
    "engine_b.imem/A_DIN[12]": [810.24, 136.08],
    "engine_b.imem/A_DIN[13]": [821.76, 136.08],
    "engine_b.imem/A_DIN[14]": [832.80, 136.08],
    "engine_b.imem/A_DIN[15]": [844.32, 136.08],
    "engine_b.imem/A_DIN[16]": [916.80, 136.08],
    "engine_b.imem/A_DIN[17]": [927.84, 136.08],
    "engine_b.imem/A_DIN[18]": [939.36, 136.08],
    "engine_b.imem/A_DIN[19]": [950.40, 136.08],
    "engine_b.imem/A_DIN[20]": [961.92, 136.08],
    "engine_b.imem/A_DIN[21]": [975.36, 139.86],
    "engine_b.imem/A_DIN[22]": [984.00, 136.08],
    "engine_b.imem/A_DIN[23]": [995.52, 136.08],
    "engine_b.imem/A_DIN[24]": [1006.56, 136.08],
    "engine_b.imem/A_DIN[25]": [1016.64, 136.08],
    "engine_b.imem/A_DIN[26]": [1029.12, 136.08],
    "engine_b.imem/A_DIN[27]": [1040.64, 136.08],
    "engine_b.imem/A_DIN[28]": [1051.68, 136.08],
    "engine_b.imem/A_DIN[29]": [1062.72, 136.08],
    "engine_b.imem/A_DIN[30]": [1074.24, 136.08],
    "engine_b.imem/A_DIN[31]": [1085.28, 136.08],
    "engine_b.imem/A_DIN[8]": [765.60, 136.08],
    "engine_b.imem/A_DIN[9]": [775.68, 136.08],
    "engine_b.imem/A_WEN": [877.92, 136.08],
}


# The corrected H7 run reached extracted all-corner STA. The following
# additions use the actual global-route and detailed-route placement snapshots
# from run 51312779643. The margin covers measured route-extraction degradation.
H7_SIGNOFF_BUFFER_SITES = {
    "_20046_/Y": [856.80, 374.22],
    "engine.imem/A_DOUT[10]": [123.36, 143.64],
    "engine.imem/A_REN": [202.56, 143.64],
    "engine_b.imem/A_DOUT[20]": [905.76, 143.64],
    "event_recorder.memory/A_DIN[0]": [1194.24, 139.86],
    "event_recorder.memory/A_DIN[1]": [1247.04, 154.98],
    "event_recorder.memory/A_DIN[2]": [1257.12, 151.20],
    "event_recorder.memory/A_DIN[3]": [1268.64, 143.64],
    "event_recorder.memory/A_DIN[4]": [1265.76, 147.42],
    "event_recorder.memory/A_DIN[5]": [1273.92, 139.86],
    "event_recorder.memory/A_DIN[6]": [1287.36, 139.86],
    "event_recorder.memory/A_DIN[7]": [1296.48, 139.86],
    "fanout784/X": [372.48, 336.42],
    "waveform_recorder.memory/A_DIN[28]": [1593.60, 510.30],
    "waveform_recorder.memory/A_DIN[4]": [1262.40, 510.30],
    "waveform_recorder.memory/A_DIN[5]": [1273.92, 510.30],
    "waveform_recorder.memory/A_DIN[6]": [1284.96, 510.30],
    "waveform_recorder.memory/A_DIN[7]": [1296.48, 510.30],
    # Append the two output-load repairs audited in run 51322551305
    # so the previous 73 buffers retain their insertion order.
    "engine_b.imem/A_DOUT[22]": [989.76, 162.54],
    "_17816_/X": [519.84, 158.76],
}


TRACE_MEMORIES = ("event_recorder.memory", "waveform_recorder.memory")
TRACE_X = {"baseline": 1217.28, "right-edge": 1304.64}


PINNED_SITES = Path(__file__).with_name("right-edge-sites.json")


def buffer_seeds(layout):
    """Starting points only. The 13 recorder sites follow the corresponding SRAM."""
    sites = {**H7_BUFFER_SITES, **H7_SIGNOFF_BUFFER_SITES}
    shift = TRACE_X[layout] - TRACE_X["baseline"]
    return {("fanout788/X" if layout == "right-edge" and target == "fanout784/X" else target):
            [round(x + shift, 2), y] if target.split("/")[0] in TRACE_MEMORIES else [x, y]
            for target, (x, y) in sites.items()}


def reviewed_sites(path, layout):
    report = json.loads(path.read_text())
    expected = buffer_seeds(layout)
    if not (report["ready"] is True and report["layout"] == layout
            and report["clock_mhz"] == 60 and report["sha"] == os.environ["GITHUB_SHA"]
            and report["run_id"] == os.environ["DIAGNOSTIC_RUN_ID"]
            and report["repository"] == os.environ["GITHUB_REPOSITORY"]
            and report["ref"] == os.environ["GITHUB_REF"]
            and report["seeds"] == expected and report["sites"].keys() == expected.keys()):
        raise ValueError("Diagnostic did not qualify this revision, branch and SRAM layout")
    sites = report["sites"]
    return validate_sites(sites, expected)


def validate_sites(sites, expected):
    if sites.keys() != expected.keys():
        raise ValueError("Buffer target inventory mismatch")
    occupied = set()
    for target, (x, y) in sites.items():
        col, row = round(x / 0.48), round(y / 3.78)
        footprint = {(col + i, row) for i in range(13)}
        if (abs(col * 0.48 - x) > 1e-6 or abs(row * 3.78 - y) > 1e-6
                or not 6 <= col <= 3586 - 13 or not 1 <= row <= 186
                or occupied.intersection(footprint)):
            raise ValueError(f"Invalid or overlapping buffer site at {target}")
        occupied.update(footprint)
    # Preserve the insertion order from H7, independent of JSON key order.
    return {target: sites[target] for target in expected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clock", type=int, choices=(20, 48, 60), default=20)
    parser.add_argument("--memory", choices=("flops", "sram"), default="flops")
    parser.add_argument("--global-route", action="store_true",
                        help="Measure the actual placement before inserting fixed-site ECO buffers")
    parser.add_argument("--without-event", action="store_true",
                        help="Exclude the event recorder for an independent hardware study")
    parser.add_argument("--waveform-only", action="store_true",
                        help="Build the H5 waveform-only candidate")
    parser.add_argument("--event-only", action="store_true", help="Build the H4 event-only candidate")
    parser.add_argument("--layout", choices=TRACE_X, default="baseline")
    parser.add_argument("--audit", type=Path, help="Reviewed right-edge placement report")
    args = parser.parse_args()
    if args.layout == "right-edge":
        if (args.clock != 60 or args.memory != "sram" or args.event_only
                or args.waveform_only or args.without_event):
            parser.error("Right-edge requires the 60 MHz dual-recorder SRAM build")
    if args.audit and (args.global_route or args.layout != "right-edge"):
        parser.error("--audit applies only to a right-edge full build")
    sites = reviewed_sites(args.audit, args.layout) if args.audit else buffer_seeds(args.layout)
    if args.layout == "right-edge" and not args.global_route and not args.audit:
        sites = validate_sites(json.loads(PINNED_SITES.read_text())["sites"], sites)
    if args.event_only and (args.waveform_only or args.without_event):
        parser.error("Select a single physical recorder configuration")
    config_path = Path("src/config.json")
    config = json.loads(config_path.read_text())
    config["CLOCK_PERIOD"] = 1000 / args.clock
    defines = ["VICARIUS_NO_EVENT_RECORDER"] if args.without_event else []
    if args.waveform_only:
        defines.append("VICARIUS_WAVEFORM_ONLY")
    elif args.event_only:
        defines.append("VICARIUS_EVENT_ONLY")
    if defines:
        config["VERILOG_DEFINES"] = defines

    if args.memory == "sram":
        for name in ("librelane_plugin_sram_pdn.py", "odb_stripes.py", "src/pdn_cfg.tcl"):
            urlretrieve(f"{EXAMPLE}/{name}", name)
        base = "pdk_dir::libs.ref/sg13cmos5l_sram"
        positions = {instance: [round(3.36 + offset, 2), 3.78]
                     for instance, offset in SRAM_X_OFFSETS.items()}
        # Right-edge ends at core x=1721.28. The stripe extension remaps
        # the crossing grid stripes onto the new SRAM power columns.
        trace_x = TRACE_X[args.layout]
        orientations = {}
        if args.waveform_only:
            positions["waveform_recorder.memory"] = [trace_x, 3.78]
        elif not args.without_event:
            positions["event_recorder.memory"] = [trace_x, 3.78]
            if not args.event_only:
                # Aligned Metal4 columns, separate rows. Signal edges face the channel.
                positions["waveform_recorder.memory"] = [trace_x, 529.20]
                orientations["waveform_recorder.memory"] = "N"
        config.update({
            "VERILOG_DEFINES": ["VICARIUS_INSTRUCTION_SRAM", *defines],
            "meta": {"flow": "Classic", "substituting_steps": {
                "+OpenROAD.GeneratePDN": "Project.ExtendPowerStripes",
                "+OpenROAD.GlobalRouting": "Odb.InsertECOBuffers",
                "+OpenROAD.FillInsertion": "Project.CheckPowerGrid",
            }},
            "INSERT_ECO_BUFFERS": [
                {"target": f"{instance}/{pin}", "buffer": "sg13cmos5l_buf_8",
                 "placement": [round(site[0] + offset, 2), site[1]]}
                for instance, offset in SRAM_X_OFFSETS.items()
                for pin, site in SRAM_INPUT_BUFFER_SITES.items()
            ] + [
                {"target": f"engine.imem/{pin}", "buffer": "sg13cmos5l_buf_8",
                 "placement": site}
                for pin, site in H3_ADDRESS_BUFFER_SITES.items()
            ],
            "RUN_POST_GRT_RESIZER_TIMING": True,
            # Preserve the dedicated output net while allowing hold buffers on
            # each ECO input. Locking the ECO instances excluded every load of
            # some shared loader nets and caused RSZ-3009 during H7 hold repair.
            "RSZ_DONT_TOUCH_RX": r"^eco_buffer_[0-9]+_net$",
            "GRT_RESIZER_SETUP_BUFFER_REMOVAL": False,
            "MACROS": {MACRO: {
                "instances": {
                    instance: {"location": position, "orientation": orientations.get(instance, "FS")}
                    for instance, position in positions.items()
                },
                "gds": [f"{base}/gds/{MACRO}.gds"],
                "lef": [f"{base}/lef/{MACRO}.lef"],
                "spice": [f"{base}/cdl/{MACRO}.cdl"],
                "lib": {
                    "*_typ_*": [f"{base}/lib/{MACRO}_typ_1p20V_25C.lib"],
                    "*_fast_*": [f"{base}/lib/{MACRO}_fast_1p32V_m55C.lib"],
                    "*_slow_*": [f"{base}/lib/{MACRO}_slow_1p08V_125C.lib"],
                },
                "vh": ["dir::imem_sram.vh"],
            }},
            "PDN_CFG": "dir::pdn_cfg.tcl",
            "STA_EXTRA_CORNER_TCL_FILE": "dir::sram_input_slew.tcl",
            "PDN_MACRO_CONNECTIONS": [
                rf"{re.escape(instance)} VPWR VGND ^VDD(ARRAY)?!$ ^VSS!$"
                for instance in positions
            ],
            # Follow the example's stripe geometry. The custom step connects
            # macro rails after the standard PDN step's connectivity check.
            "ERROR_ON_PDN_VIOLATIONS": False,
            # Match Tiny Tapeout's CMOS5L SRAM reference. Magic flags rules
            # inside the hard macro and treats its LEF Metal4 obstruction as
            # an overlap. The shuttle precheck uses KLayout on the actual GDS.
            "RUN_MAGIC_DRC": False,
            "ERROR_ON_ILLEGAL_OVERLAPS": False,
            "PDN_VPITCH": 44.96,
            "PDN_VWIDTH": 2.1,
            "PDN_VSPACING": 3.52,
            "PDN_VOFFSET": 6.15,
            "EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER": True,
        })
        if not (args.event_only or args.waveform_only or args.without_event):
            config["INSERT_ECO_BUFFERS"] = [
                {"target": target, "buffer": "sg13cmos5l_buf_8", "placement": site}
                for target, site in sites.items()
            ]
            # GRT repair reached +0.115 ns at the slow corner, but extracted
            # timing fell to -1.897 ns. Reserve 2.5 ns for routing degradation.
            config["GRT_RESIZER_SETUP_SLACK_MARGIN"] = 2.5
        if args.global_route:
            # New dual-engine placements can occupy the provisional H2 sites.
            # Measure SRAM drive, congestion and legal rows before fixing them.
            del config["meta"]["substituting_steps"]["+OpenROAD.GlobalRouting"]
            del config["INSERT_ECO_BUFFERS"]
            del config["RSZ_DONT_TOUCH_RX"]
            del config["GRT_RESIZER_SETUP_BUFFER_REMOVAL"]
            config.pop("GRT_RESIZER_SETUP_SLACK_MARGIN", None)
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    info = Path("info.yaml")
    text, count = re.subn(r"(?m)^(  clock_hz:\s*)\d+", rf"\g<1>{args.clock * 1_000_000}", info.read_text())
    if count != 1:
        raise ValueError("Expected one clock_hz entry in info.yaml")
    info.write_text(text)


if __name__ == "__main__":
    main()
