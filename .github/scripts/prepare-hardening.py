"""Configure a disposable Tiny Tapeout checkout for a timing or SRAM experiment."""

import argparse
import json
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
    args = parser.parse_args()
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
        # 27 stripe pitches from lane A, on the same legal row/site grid.
        orientations = {}
        if args.waveform_only:
            positions["waveform_recorder.memory"] = [1217.28, 3.78]
        elif not args.without_event:
            positions["event_recorder.memory"] = [1217.28, 3.78]
            if not args.event_only:
                # Aligned Metal4 columns, separate rows. Signal edges face the channel.
                positions["waveform_recorder.memory"] = [1217.28, 529.20]
                orientations["waveform_recorder.memory"] = "N"
        config.update({
            "VERILOG_DEFINES": ["VICARIUS_INSTRUCTION_SRAM", *defines],
            "meta": {"flow": "Classic", "substituting_steps": {
                "+OpenROAD.GeneratePDN": "Project.ExtendPowerStripes",
                "+OpenROAD.GlobalRouting": "Odb.InsertECOBuffers",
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
            # Allow delay repair upstream of the buffer and keep its output as the macro's driver.
            "RSZ_DONT_TOUCH_RX": r"^eco_buffer_[0-9]+(_net)?$",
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
        if args.global_route:
            # New dual-engine placements can occupy the provisional H2 sites.
            # Measure SRAM drive, congestion and legal rows before fixing them.
            del config["meta"]["substituting_steps"]["+OpenROAD.GlobalRouting"]
            del config["INSERT_ECO_BUFFERS"]
            del config["RSZ_DONT_TOUCH_RX"]
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    info = Path("info.yaml")
    text, count = re.subn(r"(?m)^(  clock_hz:\s*)\d+", rf"\g<1>{args.clock * 1_000_000}", info.read_text())
    if count != 1:
        raise ValueError("Expected one clock_hz entry in info.yaml")
    info.write_text(text)


if __name__ == "__main__":
    main()
