"""Run the full gate-level inventory in parallel on one CI runner."""

import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET


TEST_DIR = Path(__file__).resolve().parent
BUILD_DIR = TEST_DIR / "sim_build" / "gl-shards"
MODULES = ("test", "test_waveform", "test_dual_trace")


def test_inventory():
    tests = []
    for module in MODULES:
        tree = ast.parse((TEST_DIR / f"{module}.py").read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.AsyncFunctionDef) and any(
                ast.unparse(decorator).startswith("cocotb.test(")
                for decorator in node.decorator_list
            ):
                tests.append(f"{module}.{node.name}")
    assert tests and len(tests) == len(set(tests))
    return tests


def run_shard(index):
    from cocotb_tools.runner import get_runner

    sys.path.insert(0, str(TEST_DIR))
    names = json.loads((BUILD_DIR / "inventory.json").read_text())[index]
    group_dir = BUILD_DIR / f"shard-{index}"
    group_dir.mkdir(parents=True, exist_ok=True)
    netlist = TEST_DIR / "gate_level_netlist.v"
    pdk = os.environ.get("PDK", "ihp-sg13cmos5l")
    prefix = pdk.removeprefix("ihp-")
    libs = Path(os.environ["PDK_ROOT"]) / pdk / "libs.ref"
    stdcells = libs / f"{prefix}_stdcell" / "verilog"
    sources = [libs / f"{prefix}_io" / "verilog" / f"{prefix}_io.v"]
    sources.extend(stdcells.glob(f"{prefix}_udp.v"))
    sources += [stdcells / f"{prefix}_stdcell.v", netlist, TEST_DIR / "tb.v"]
    if "RM_IHPSG13_1P_256x32_c2_bm_bist" in netlist.read_text():
        model_dir = libs / f"{prefix}_sram" / "verilog"
        sources.extend(model_dir / name for name in (
            "RM_IHPSG13_1P_core_behavioral_bm_bist.v",
            "RM_IHPSG13_1P_256x32_c2_bm_bist.v",
        ))
    runner = get_runner("icarus")
    runner.build(sources=sources, hdl_toplevel="tb", build_dir=group_dir,
                 defines={"GL_TEST": 1, "FUNCTIONAL": 1, "SIM": 1, "VICARIUS_NO_DUMP": 1})
    runner.test(hdl_toplevel="tb", test_module=",".join(MODULES), test_dir=group_dir,
                results_xml=group_dir / "results.xml", waves=False,
                test_filter="^(?:" + "|".join(map(re.escape, names)) + ")$")


def launch(index):
    group_dir = BUILD_DIR / f"shard-{index}"
    group_dir.mkdir(parents=True, exist_ok=True)
    print(f"Starting gate-level shard {index}", flush=True)
    env = os.environ.copy()
    for key in ("COCOTB_TEST_FILTER", "COCOTB_TESTCASE", "WAVES"):
        env.pop(key, None)
    with (group_dir / "run.log").open("w", encoding="utf-8") as log:
        result = subprocess.run([sys.executable, __file__, "--shard", str(index)],
                                env=env, stdout=log, stderr=subprocess.STDOUT)
    print(f"Gate-level shard {index} finished with exit {result.returncode}", flush=True)
    return result.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shard", type=int)
    args = parser.parse_args()
    if args.shard is not None:
        run_shard(args.shard)
        return 0
    tests = test_inventory()
    workers = min(4, os.cpu_count() or 1)
    count = min(len(tests), workers * 2)
    groups = [tests[index::count] for index in range(count)]
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    (BUILD_DIR / "inventory.json").write_text(json.dumps(groups, indent=2))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        exits = list(pool.map(launch, range(count)))

    # The action expects results.xml; retain only actually executed cases.
    combined = ET.Element("testsuites")
    suite = ET.SubElement(combined, "testsuite", name="Vicarius gate-level regression")
    executed = []
    failures = []
    for index in range(count):
        path = BUILD_DIR / f"shard-{index}" / "results.xml"
        if not path.exists():
            continue
        for case in ET.parse(path).findall(".//testcase"):
            if case.find("skipped") is not None:
                continue
            full_name = f"{case.get('classname')}.{case.get('name')}"
            executed.append(full_name)
            if case.find("failure") is not None or case.find("error") is not None:
                failures.append(full_name)
            suite.append(case)
    missing = sorted(set(tests) - set(executed))
    duplicates = sorted(name for name in set(executed) if executed.count(name) > 1)
    extras = sorted(set(executed) - set(tests))
    suite.set("tests", str(len(executed)))
    suite.set("failures", str(len(failures)))
    ET.ElementTree(combined).write(TEST_DIR / "results.xml", encoding="utf-8", xml_declaration=True)
    print(json.dumps({"expected": len(tests), "executed": len(executed), "failures": failures,
                      "missing": missing, "duplicates": duplicates, "extras": extras,
                      "shard_exit_codes": exits}, indent=2), flush=True)
    return int(bool(any(exits) or missing or duplicates or extras or failures))


if __name__ == "__main__":
    raise SystemExit(main())
