"""Configure a disposable Tiny Tapeout checkout for a timing or SRAM experiment."""

import argparse
import json
from pathlib import Path
import re
from urllib.request import urlretrieve


EXAMPLE = ("https://raw.githubusercontent.com/TinyTapeout/ttihp-cmos5l-sram-example/"
           "15ac9bc8560384d1ca7b24e5df0b7b82357d98db")
MACRO = "RM_IHPSG13_1P_256x32_c2_bm_bist"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clock", type=int, choices=(20, 48, 60), default=20)
    parser.add_argument("--memory", choices=("flops", "sram"), default="flops")
    args = parser.parse_args()
    config_path = Path("src/config.json")
    config = json.loads(config_path.read_text())
    config["CLOCK_PERIOD"] = 1000 / args.clock

    if args.memory == "sram":
        for name in ("librelane_plugin_sram_pdn.py", "odb_stripes.py", "src/pdn_cfg.tcl"):
            urlretrieve(f"{EXAMPLE}/{name}", name)
        base = "pdk_dir::libs.ref/sg13cmos5l_sram"
        config.update({
            "VERILOG_DEFINES": ["VICARIUS_INSTRUCTION_SRAM"],
            "meta": {"flow": "Classic", "substituting_steps": {
                "+OpenROAD.GeneratePDN": "Project.ExtendPowerStripes",
            }},
            "MACROS": {MACRO: {
                "instances": {"engine.imem": {"location": [3.36, 3.78], "orientation": "FS"}},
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
                r"engine\.imem VPWR VGND ^VDD(ARRAY)?!$ ^VSS!$",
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
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    info = Path("info.yaml")
    text, count = re.subn(r"(?m)^(  clock_hz:\s*)\d+", rf"\g<1>{args.clock * 1_000_000}", info.read_text())
    if count != 1:
        raise ValueError("Expected one clock_hz entry in info.yaml")
    info.write_text(text)


if __name__ == "__main__":
    main()
