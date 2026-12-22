"""Regression checks for the V1.0 planning estimates, independent of the PDK."""

import unittest

from area_budget import ADVERSE, STANDARD, budget


class AreaBudget(unittest.TestCase):
    def test_dual_trace(self):
        core, rows, stressed, left = budget(2, "dual", **STANDARD)
        self.assertAlmostEqual(core, 100 * (398_948 + 4 * 49_488.5) / 1_208_170)
        self.assertAlmostEqual(rows, 100 * 398_948 / 944_170)
        self.assertAlmostEqual(stressed, 100 * 458_790.2 / 944_170)
        self.assertAlmostEqual(left, 107_711.8)

    def test_independent_recorders(self):
        headroom = {mode: budget(2, mode, **STANDARD)[3]
                    for mode in ("none", "events", "waveform", "dual")}
        self.assertAlmostEqual(headroom["events"] - headroom["dual"],
                               66_000 * 0.60 + 26_000 * 1.15)
        self.assertAlmostEqual(headroom["waveform"] - headroom["dual"],
                               66_000 * 0.60 + 10_000 * 1.15)
        self.assertAlmostEqual(headroom["none"] + headroom["dual"],
                               headroom["events"] + headroom["waveform"])

    def test_adverse_limit(self):
        self.assertAlmostEqual(budget(2, "dual", **ADVERSE)[3], -3_435.6)
        limit = dict(ADVERSE, waveform=37_137)
        self.assertAlmostEqual(budget(2, "dual", **limit)[3], 0)
        self.assertGreater(budget(2, "events", **ADVERSE)[3], 0)

    def test_no_usable_rows(self):
        with self.assertRaises(ValueError):
            budget(2, "dual", **dict(STANDARD, blocked=310_000))


if __name__ == "__main__":
    unittest.main()
