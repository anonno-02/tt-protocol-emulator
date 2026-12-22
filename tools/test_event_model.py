"""Run with python -m unittest discover -s tools -p test_event_model.py."""

import random
import sys
import unittest
from pathlib import Path

from event_model import MAX_DELTA, MAX_WAIT, Result, Window, capture, decode, evaluate, marked

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test"))
from dht_program import dht_response, reading_bytes
from spi_program import spi_burst_packet
from uart_program import drive, open_drain


class EventStudy(unittest.TestCase):
    def test_existing_program_markers(self):
        spi, _ = spi_burst_packet([0x96, 0, 0xA7], [0x35, 0xFF, 0xC2],
                                  mode=0, bus_hz=2_500_000, start=61)
        dht, _ = dht_response(reading_bytes("dht22", 658, -123))
        self.assertEqual((len(spi), len(dht)), (23, 161))
        self.assertEqual(spi[19], drive(1, 1, 4))
        self.assertEqual(dht[74], 0xB00007)
        self.assertEqual(dht[78], open_drain(1, 4800, 0))
        for program, tags in [(spi, {19: 1}), (dht, {74: 1, 78: 2})]:
            image = [marked(word, tags.get(i, 0)) for i, word in enumerate(program)]
            self.assertEqual([word & 0xFFFFFF for word in image], program)
            self.assertEqual({i: w >> 24 for i, w in enumerate(image) if w >> 24}, tags)

    def test_deadlines(self):
        rule = Window(1, 256, 60_000, 120_000)
        for gap, status in [(59_999, "early"), (60_000, "pass"), (120_000, "pass"),
                            (120_001, "timeout"), (None, "timeout")]:
            events = [(100, 1)] + ([] if gap is None else [(100 + gap, 256)])
            results, busy = evaluate(rule, events, 130_000)
            self.assertFalse(busy)
            self.assertEqual(results, [Result(100, 100 + (gap or 120_001), status)])
            self.assertEqual(results[0].visible, 104 + (gap or 120_001))

    def test_same_cycle_and_rearming(self):
        rule = Window(1, 256, 0, 3)
        events = [(1, 257), (2, 1), (4, 1), (5, 256), (6, 1), (10, 257), (11, 257)]
        self.assertEqual(evaluate(rule, events, 11),
                         ([Result(1, 1, "pass"), Result(2, 5, "pass"),
                           Result(6, 10, "timeout"), Result(11, 11, "pass")], True))

    def test_two_rules_reclassify_one_recording(self):
        # Synthetic commit cycles, not a pin-level run of the proposed engines.
        stream = [(0, 1), (60_000, 256), (61_800, 512)]
        words, lost = capture(stream, 62_000)
        self.assertFalse(lost)
        for rule, verdict in [
            (Window(1, 256, 60_000, 120_000), Result(0, 60_000, "pass")),
            (Window(256, 512, 1_740, 1_860), Result(60_000, 61_800, "pass")),
            (Window(1, 256, 60_001, 120_000), Result(0, 60_000, "early")),
        ]:
            self.assertEqual(evaluate(rule, decode(words), 62_000), ([verdict], False))

    def test_counter_limit_and_invalid_inputs(self):
        rule = Window(1, 2, 0, MAX_WAIT)
        self.assertEqual(evaluate(rule, [(0, 1)], MAX_WAIT), ([], False))
        self.assertEqual(evaluate(rule, [(0, 1)], MAX_WAIT + 1),
                         ([Result(0, MAX_WAIT + 1, "timeout")], False))
        for args in [(1, 2, 0, MAX_WAIT + 1), (0, 2, 0, 1), (1, 2, 3, 2)]:
            with self.assertRaises(ValueError):
                Window(*args)
        with self.assertRaises(ValueError):
            marked(1 << 24, 1)
        with self.assertRaises(ValueError):
            marked(10, 256)

    def test_gap_and_overflow(self):
        events = [(0, 0xABCD), (MAX_DELTA, 1), (3 * MAX_DELTA + 1, 2)]
        words, lost = capture(events, 4 * MAX_DELTA + 1)
        self.assertFalse(lost)
        self.assertEqual(len(words), 6)
        self.assertEqual(list(decode(words)), events)
        dense = [(n, 1) for n in range(256)]
        self.assertFalse(capture(dense, 255)[1])
        words, lost = capture(dense + [(256, 2)], 256)
        self.assertTrue(lost)
        self.assertEqual(list(decode(words)), dense)
        self.assertTrue(capture([], MAX_DELTA * 257)[1])

    def test_sparse_replay_against_clock_steps(self):
        rng = random.Random(60)
        for _ in range(100):
            rule = Window(1, 256, rng.randrange(6), rng.randrange(6, 21))
            events, expected = [], []
            busy, age = False, None
            for tick in range(512):
                mask = rng.choice([0, 0, 0, 0, 1, 256, 257, 2])
                if mask:
                    events.append((tick, mask))
                if mask & 1:
                    if age is None:
                        age = 0
                    else:
                        busy = True
                if age is None:
                    continue
                if age > rule.maximum:
                    status = "timeout"
                elif mask & 256:
                    status = "pass" if age >= rule.minimum else "early"
                else:
                    age += 1
                    continue
                expected.append(Result(tick - age, tick, status))
                age = None
            self.assertEqual(evaluate(rule, events, 511), (expected, busy))
            words, lost = capture(events, 511)
            self.assertEqual(list(decode(words)), events[:256])
            self.assertEqual(lost, len(events) > 256)


if __name__ == "__main__":
    unittest.main()
