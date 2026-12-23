"""Run the Vicarius RTL suite with Icarus and cocotb, without GNU Make."""

import argparse
import os
from pathlib import Path

from cocotb_tools.check_results import get_results
from cocotb_tools.runner import get_runner


def main(test_module="test"):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sram-model-dir", type=Path, help="Directory containing the two IHP SRAM Verilog models.")
    parser.add_argument("--waveform-only", action="store_true", help="Build the H5 waveform-only candidate")
    parser.add_argument("--compatibility", action="store_true", help="Run H1-H3 compatibility on the waveform-only build")
    parser.add_argument("--event-only", action="store_true", help="Build the H4 event-only candidate")
    args = parser.parse_args()
    if args.event_only and args.waveform_only:
        parser.error("Select one independent recorder")
    if args.compatibility and not args.waveform_only:
        parser.error("--compatibility requires --waveform-only")
    test_dir = Path(__file__).resolve().parent
    src_dir = test_dir.parent / "src"
    build_dir = test_dir / "sim_build" / "rtl-runner"
    sources = [src_dir / file for file in ("project.v", "loader.v", "engine.v", "burst.v", "timing_rule.v", "event_recorder.v", "waveform_recorder.v")] + [test_dir / "tb.v"]
    defines = {}
    if args.sram_model_dir:
        build_dir = test_dir / "sim_build" / "rtl-sram"
        sources.extend(args.sram_model_dir.resolve() / name for name in (
            "RM_IHPSG13_1P_core_behavioral_bm_bist.v",
            "RM_IHPSG13_1P_256x32_c2_bm_bist.v",
        ))
        defines = {"VICARIUS_INSTRUCTION_SRAM": 1, "FUNCTIONAL": 1, "SIM": 1}
    if args.waveform_only:
        defines["VICARIUS_WAVEFORM_ONLY"] = 1
        build_dir = build_dir / "waveform-only"
        if test_module == "test" and not args.compatibility:
            test_module = "test_waveform"
    if args.event_only:
        defines["VICARIUS_EVENT_ONLY"] = 1
        build_dir = build_dir / "event-only"
    if test_module == "test" and not args.event_only and not args.waveform_only:
        test_module = "test,test_waveform,test_dual_trace"
    elif test_module != "test":
        build_dir = build_dir / test_module
    runner = get_runner("icarus")
    runner.build(
        sources=sources,
        defines=defines,
        hdl_toplevel="tb",
        build_dir=build_dir,
    )
    test_filter = os.environ.get("COCOTB_TEST_FILTER", "")
    if args.compatibility:
        test_filter = r"^(?!.*test_h4_)" + (f"(?=.*(?:{test_filter}))" if test_filter else "") + ".*$"
    results = runner.test(
        hdl_toplevel="tb",
        test_module=test_module,
        test_dir=build_dir,
        results_xml=build_dir / "results.xml",
        test_filter=test_filter or None,
    )
    count, failed = get_results(results)
    print(f"RTL results: {count} tests, {failed} failures. {results}")
    return int(count == 0 or failed != 0)


if __name__ == "__main__":
    raise SystemExit(main())
