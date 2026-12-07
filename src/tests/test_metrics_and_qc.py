"""Tests for evaluation/metrics.py and src/engine/audio/qc.py (offline)."""

import io
import math
from pathlib import Path
import sys
import unittest
import wave

_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_ROOT), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np

from engine.audio.qc import check_enrollment_quality, compute_audio_qc
from evaluation.metrics import compute_speed_metrics, compute_text_accuracy, normalize_eval_text


def _make_sine_wav_bytes(duration_s: float = 6.0, sr: int = 16000, amp: float = 0.25) -> bytes:
    n = int(duration_s * sr)
    t = np.linspace(0.0, duration_s, n, endpoint=False)
    samples = amp * np.sin(2.0 * math.pi * 220.0 * t)
    # Add short quiet gaps so speech/noise percentile SNR > 10 dB cleanly
    samples[: int(0.8 * sr)] = 0.0005 * np.sin(2.0 * math.pi * 60.0 * t[: int(0.8 * sr)])
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class TestMetricsAndQC(unittest.TestCase):
    def test_audio_qc_clean_wav_passes(self):
        wav = _make_sine_wav_bytes(duration_s=6.0, sr=16000, amp=0.3)
        qc = compute_audio_qc(wav)
        self.assertAlmostEqual(qc.duration_s, 6.0, places=2)
        self.assertEqual(qc.sample_rate, 16000)
        self.assertGreater(qc.snr_db, 15.0)
        ok, reasons = check_enrollment_quality(qc)
        self.assertTrue(ok, reasons)

    def test_audio_qc_rejects_too_quiet_and_clipped(self):
        quiet_wav = _make_sine_wav_bytes(duration_s=6.0, sr=16000, amp=0.0001)
        ok_q, reasons_q = check_enrollment_quality(compute_audio_qc(quiet_wav))
        self.assertFalse(ok_q)
        self.assertTrue(any("quiet" in r.lower() or "silence" in r.lower() for r in reasons_q))

        clipped_wav = _make_sine_wav_bytes(duration_s=6.0, sr=16000, amp=1.0)
        ok_c, reasons_c = check_enrollment_quality(compute_audio_qc(clipped_wav))
        self.assertFalse(ok_c)
        self.assertTrue(any("clipping" in r.lower() for r in reasons_c))

    def test_text_accuracy_tamil_and_english(self):
        self.assertEqual(normalize_eval_text("வணக்கம்! இன்று, 2026."), "வணக்கம் இன்று 2026")
        exact = compute_text_accuracy("வணக்கம் நண்பா!", "வணக்கம் நண்பா")
        self.assertEqual(exact["wer"], 0.0)
        self.assertEqual(exact["cer"], 0.0)

        diff = compute_text_accuracy("hello world", "hello there")
        self.assertEqual(diff["wer"], 0.5)
        self.assertGreater(diff["cer"], 0.0)

    def test_speed_metrics(self):
        sm = compute_speed_metrics(gen_time_s=2.0, audio_duration_s=10.0, prompt_time_s=0.5)
        self.assertEqual(sm["rtf_gen"], 0.2)
        self.assertEqual(sm["rtf_total"], 0.25)
        self.assertEqual(sm["ttfa_s"], 2.5)


if __name__ == "__main__":
    unittest.main()
