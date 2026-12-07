"""Offline tests for evaluation/naturalness.py (T1.5) and evaluation/analyze_listening.py (T7.3)."""

import csv
import io
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_ROOT), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np
import soundfile as sf

from evaluation.analyze_listening import analyze_listening_csv
from evaluation.naturalness import score_acoustic_naturalness


def _speech_like_wav(sr: int = 24000) -> bytes:
    t = np.linspace(0, 3.0, 3 * sr, endpoint=False, dtype=np.float32)
    sig = 0.22 * np.sin(2.0 * np.pi * 180.0 * t).astype(np.float32)
    sig[: int(0.6 * sr)] = 0.0005 * np.sin(2.0 * np.pi * 60.0 * t[: int(0.6 * sr)])
    buf = io.BytesIO()
    sf.write(buf, sig, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class TestEvaluationTools(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_naturalness_acoustic_proxy_range(self):
        res = score_acoustic_naturalness(_speech_like_wav())
        self.assertGreaterEqual(res["proxy_mos"], 1.0)
        self.assertLessEqual(res["proxy_mos"], 5.0)
        self.assertIn("warning", res)

    def test_listening_csv_analyzer_and_chart_generation(self):
        csv_file = self.tmp / "ratings.csv"
        chart_file = self.tmp / "summary.png"
        rows = [
            ["L01", "S1", "true", "4", "5", "A", "clear"],
            ["L02", "S1", "true", "5", "4", "A", "natural"],
            ["L03", "S2", "true", "3", "3", "B", "robotic"],
        ]
        with open(csv_file, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["listener_id", "sample_id", "native_tamil", "mos", "smos", "ab_preference", "notes"])
            w.writerows(rows)

        rep = analyze_listening_csv(csv_file, chart_out=chart_file)
        self.assertEqual(rep["total_ratings"], 3)
        self.assertEqual(rep["unique_listeners"], 3)
        self.assertAlmostEqual(rep["overall_mos"]["mean"], 4.0, places=2)
        self.assertTrue(chart_file.is_file())


if __name__ == "__main__":
    unittest.main()
