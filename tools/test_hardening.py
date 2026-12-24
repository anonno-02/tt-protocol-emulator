"""Offline tests of the H7 workflow, with no PDK downloads or repository edits."""

import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / ".github" / "scripts"
generate = SCRIPTS / "prepare-hardening.py"
audit = runpy.run_path(str(SCRIPTS / "audit-buffers.py"))
build = audit["hardening"]
ENV = dict(GITHUB_SHA="abc", GITHUB_REF="refs/heads/example", DIAGNOSTIC_RUN_ID="123",
           GITHUB_REPOSITORY="owner/repo")


class HardeningTests(unittest.TestCase):
    def config(self, *args, report=None):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            Path("src").mkdir()
            Path("src/config.json").write_text("{}")
            Path("info.yaml").write_text("  clock_hz: 20000000\n")
            argv = [str(generate), "--clock", "60", "--memory", "sram", *args]
            if report is not None:
                Path("report.json").write_text(json.dumps(report))
                argv.extend(["--audit", "report.json"])
            with patch.object(sys, "argv", argv), patch.dict(os.environ, ENV), patch(
                    "urllib.request.urlretrieve"), contextlib.redirect_stderr(io.StringIO()):
                runpy.run_path(str(generate), run_name="__main__")
            return json.loads(Path("src/config.json").read_text())

    def report(self):
        seeds = build["buffer_seeds"]("right-edge")
        return dict(seeds=seeds, sites=json.loads(json.dumps(seeds)), ready=True,
                    sha="abc", ref="refs/heads/example", repository="owner/repo",
                    layout="right-edge", run_id="123", clock_mhz=60)

    def test_candidates(self):
        base = self.config()
        self.assertEqual(base, self.config("--layout", "baseline"))
        self.assertEqual(len(base["INSERT_ECO_BUFFERS"]), 75)
        diag = self.config("--layout", "right-edge", "--global-route")
        self.assertNotIn("INSERT_ECO_BUFFERS", diag)
        self.assertNotIn("+OpenROAD.GlobalRouting", diag["meta"]["substituting_steps"])
        self.assertAlmostEqual(diag["CLOCK_PERIOD"], 1000/60)
        report = self.report()
        report["sites"]["engine.imem/A_DIN[10]"] = [113.76, 139.86]
        full = self.config("--layout", "right-edge", report=report)
        self.assertEqual(full["GRT_RESIZER_SETUP_SLACK_MARGIN"], 2.5)
        self.assertEqual(full["MACROS"], diag["MACROS"])
        macros = full["MACROS"][build["MACRO"]]["instances"]
        self.assertEqual(len(macros), 4)
        for name, position in macros.items():
            old = base["MACROS"][build["MACRO"]]["instances"][name]
            if name in build["TRACE_MEMORIES"]:
                self.assertEqual(position["location"], [1304.64, old["location"][1]])
                self.assertEqual(position["orientation"], old["orientation"])
            else:
                self.assertEqual(position, old)
        self.assertEqual([b["target"] for b in full["INSERT_ECO_BUFFERS"]],
                         [b["target"].replace("fanout784/X", "fanout788/X") for b in base["INSERT_ECO_BUFFERS"]])
        for item in full["INSERT_ECO_BUFFERS"]:
            self.assertEqual(item["placement"], report["sites"][item["target"]])
        seeds = build["buffer_seeds"]("baseline")
        self.assertEqual(sum(v != report["seeds"][k.replace("fanout784/X", "fanout788/X")] for k, v in seeds.items()), 13)

    def test_pinned_full_build(self):
        buffers = self.config("--layout", "right-edge")["INSERT_ECO_BUFFERS"]
        sites = {b["target"]: b["placement"] for b in buffers}
        self.assertEqual(len(sites), 75)
        self.assertEqual(sites, json.loads(build["PINNED_SITES"].read_text())["sites"])
        self.assertEqual(sites["fanout788/X"], [1322.88, 260.82])
        self.assertNotIn("fanout784/X", sites)

    def test_reject_wrong_inputs(self):
        for args in (("--memory", "flops", "--global-route"), ("--clock", "48", "--global-route"),
                     ("--event-only", "--global-route"), ("--without-event", "--global-route")):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.config("--layout", "right-edge", *args)
        with self.assertRaises(SystemExit):
            self.config(report=self.report())

    def test_reject_stale_or_invalid_sites(self):
        for key, value in (("sha", "stale"), ("ref", "wrong"), ("run_id", "456"), ("ready", False),
                           ("repository", "other"), ("layout", "baseline"), ("clock_mhz", 48)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.config("--layout", "right-edge", report={**self.report(), key: value})
        for bad in ([205.44, 136.08], [10.11, 136.08], [1721.28, 136.08], None):
            report = self.report()
            if bad:
                report["sites"]["engine.imem/A_DIN[10]"] = bad
            else:
                report["sites"].pop("engine.imem/A_DIN[10]")
            with self.subTest(site=bad), self.assertRaises(ValueError):
                self.config("--layout", "right-edge", report=report)

    def test_both_snapshots_and_mutual_exclusion(self):
        # Only sites 13..38 are free in both stages, exactly two buf_8 cells.
        snapshots = [({136080: (1 << 52) - (1 << 13)}, {}), ({136080: (1 << 39) - 1}, {})]
        seeds = {"a": [0, 136.08], "b": [12.48, 136.08], "c": [18.72, 136.08]}
        self.assertEqual(audit["place"](snapshots, seeds, 6240),
                         {"a": [6.24, 136.08], "b": [12.48, 136.08]})


if __name__ == "__main__":
    unittest.main()
