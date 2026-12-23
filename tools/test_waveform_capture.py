import tempfile
import unittest
from pathlib import Path
from waveform_capture import WaveformCapture


class WaveformReadback(unittest.TestCase):
    def test_rounded_vcd_and_non_sample_trigger(self):
        # Trigger at cycle 7, samples at 6 and 12, truncated after trigger.
        header = [0x00021702, 13, 7, 6, (1<<26)|(5<<16)|(1<<8)|255]
        capture = WaveformCapture.from_words(header+[0x00010101,0x10010102])
        self.assertEqual(capture.samples,((6,0x00010101),(12,0x10010102)))
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"trace.vcd"
            capture.write_vcd(path)
            text=path.read_text()
            self.assertIn("#100000\n",text)
            self.assertIn("#116667\n1t\n",text)
            self.assertIn("#200000\n",text)

    def test_malformed_streams(self):
        valid=[0x00011702, 12, 7, 12, (1<<26)|(5<<16),0x10000000]
        WaveformCapture.from_words(valid)
        for index, replacement in ((0,0x00011703),(1,11),(2,13),(3,11),
                                   (4,0x80000000),(5,0x20000000)):
            bad=valid.copy();bad[index]=replacement
            with self.assertRaises(ValueError):
                WaveformCapture.from_words(bad)


if __name__ == "__main__":
    unittest.main()
