"""Run the Vicarius RTL suite with Icarus and cocotb, without GNU Make."""

import argparse
from pathlib import Path

from cocotb_tools.check_results import get_results
from cocotb_tools.runner import get_runner


def main(test_module="test"):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sram-model-dir", type=Path, help="Directory containing the two IHP SRAM Verilog models.")
    args = parser.parse_args()
    test_dir = Path(__file__).resolve().parent
    src_dir = test_dir.parent / "src"
    build_dir = test_dir / "sim_build" / "rtl-runner"
    sources = [src_dir / file for file in ("project.v", "loader.v", "engine.v", "burst.v", "timing_rule.v", "event_recorder.v")] + [test_dir / "tb.v"]
    defines = {}
    if args.sram_model_dir:
        build_dir = test_dir / "sim_build" / "rtl-sram"
        sources.extend(args.sram_model_dir.resolve() / name for name in (
            "RM_IHPSG13_1P_core_behavioral_bm_bist.v",
            "RM_IHPSG13_1P_256x32_c2_bm_bist.v",
        ))
        defines = {"VICARIUS_INSTRUCTION_SRAM": 1, "FUNCTIONAL": 1, "SIM": 1}
    if test_module != "test":
        build_dir = build_dir / test_module
    runner = get_runner("icarus")
    runner.build(
        sources=sources,
        defines=defines,
        hdl_toplevel="tb",
        build_dir=build_dir,
    )
    results = runner.test(
        hdl_toplevel="tb",
        test_module=test_module,
        test_dir=build_dir,
        results_xml=build_dir / "results.xml",
    )
    count, failed = get_results(results)
    print(f"RTL results: {count} tests, {failed} failures. {results}")
    return int(count == 0 or failed != 0)


if __name__ == "__main__":
    raise SystemExit(main())
