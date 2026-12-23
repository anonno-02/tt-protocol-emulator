import tempfile
import unittest
from pathlib import Path

from event_capture import EventCapture
from event_model import Window


class CaptureReadback(unittest.TestCase):
    def test_decode_csv_and_replay(self):
        capture = EventCapture.from_words([0x00020101, 100, 0x00010001, 0x00200100])
        self.assertEqual(capture.events, ((1, 1), (33, 0x100)))
        results, overlap = capture.replay(Window(1, 0x100, 32, 32))
        self.assertEqual((results[0].status, results[0].visible, overlap), ("pass", 37, False))
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "events.csv"
            capture.write_csv(dest)
            self.assertEqual(dest.read_text().splitlines(),
                             ["cycle,time_ps,tags_a,tags_b", "1,16667,01,00", "33,550000,00,01"])

    def test_full_and_lost_replay_prefix(self):
        data = [0x00010001] * 256
        complete = EventCapture.from_words([0x01000301, 300, *data])
        limited = EventCapture.from_words([0x01000701, 300, *data])
        self.assertEqual(complete.replay_end, 300)
        self.assertEqual(limited.replay_end, 256)
        self.assertTrue(complete.full)
        self.assertTrue(limited.lost)

    def test_disabled_and_invalid_headers(self):
        disabled = EventCapture.from_words([1, 0])
        self.assertFalse(disabled.enabled)
        with self.assertRaises(ValueError):
            disabled.replay(Window(1, 2, 0, 1))
        for bad in ([0, 0], [0x10001, 0], [0x701, 0], [0x101, 65535],
                    [0x10101, 2, 0x00010000], [0x20101, 2, 0x00010001, 1],
                    [0x10101, 0, 0x00010001], [0x901, 0]):
            with self.assertRaises(ValueError, msg=str(bad)):
                EventCapture.from_words(bad)


if __name__ == "__main__":
    unittest.main()
