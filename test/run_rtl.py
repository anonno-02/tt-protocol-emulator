"""Run the Vicarius RTL suite with Icarus and cocotb, without GNU Make."""

from pathlib import Path

from cocotb_tools.check_results import get_results
from cocotb_tools.runner import get_runner


def main():
    test_dir = Path(__file__).resolve().parent
    src_dir = test_dir.parent / "src"
    build_dir = test_dir / "sim_build" / "rtl-runner"
    runner = get_runner("icarus")
    runner.build(
        sources=[src_dir / file for file in ("project.v", "loader.v", "engine.v")]
        + [test_dir / "tb.v"],
        hdl_toplevel="tb",
        build_dir=build_dir,
    )
    results = runner.test(
        hdl_toplevel="tb",
        test_module="test",
        test_dir=build_dir,
        results_xml=build_dir / "results.xml",
    )
    count, failed = get_results(results)
    print(f"RTL results: {count} tests, {failed} failures. {results}")
    return int(count == 0 or failed != 0)


if __name__ == "__main__":
    raise SystemExit(main())
