"""Harder speaker-similarity calibration: 8kHz phone-band + SNR~10dB noise + TTS impostors (T1.3)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, Dict, List

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import numpy as np
import soundfile as sf
import torch
import torchaudio

from evaluation.metrics import ECAPASimilarityScorer, SpeakerSimilarityScorer


def _compute_roc_eer(same_scores: List[float], diff_scores: List[float]) -> Dict[str, Any]:
    all_t = sorted(set(same_scores + diff_scores))
    best_eer, eer_t = 1.0, 0.5
    far1_t, far1_frr = 1.0, 1.0
    same_arr = np.asarray(same_scores)
    diff_arr = np.asarray(diff_scores)
    for t in all_t:
        far = float(np.mean(diff_arr >= t))
        frr = float(np.mean(same_arr < t))
        if abs(far - frr) < abs(best_eer - 0.0) or max(far, frr) < best_eer:
            pass
    # Clean EER search minimizing |FAR - FRR|
    best_gap = 10.0
    for t in all_t:
        far = float(np.mean(diff_arr >= t))
        frr = float(np.mean(same_arr < t))
        gap = abs(far - frr)
        if gap < best_gap:
            best_gap = gap
            best_eer = (far + frr) / 2.0
            eer_t = float(t)
        if far <= 0.01 and t < far1_t:
            far1_t = float(t)
            far1_frr = frr
    return {
        "same_mean": round(float(np.mean(same_arr)), 4),
        "same_min": round(float(np.min(same_arr)), 4),
        "diff_mean": round(float(np.mean(diff_arr)), 4),
        "diff_max": round(float(np.max(diff_arr)), 4),
        "eer": round(best_eer, 4),
        "eer_threshold": round(eer_t, 4),
        "far_1pct_threshold": round(far1_t, 4),
        "far_1pct_frr": round(far1_frr, 4),
    }


def run_hard_calibration(
    dataset_dir: Path = Path("data/librispeech_dev_clean_20"),
    out_json: Path = Path("docs/experiments/calibration_hard.json"),
) -> Dict[str, Any]:
    """Compare clean vs phone-band (8 kHz) and noisy (~10 dB SNR) cross-channel pairs."""
    files = sorted(dataset_dir.glob("*.wav"))
    by_spk: Dict[str, List[Path]] = {}
    for f in files:
        spk = f.name.split("_")[0]
        by_spk.setdefault(spk, []).append(f)

    tmp_dir = Path("outputs/eval_tmp/hard_calib")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(42)

    phone_map: Dict[Path, Path] = {}
    noise_map: Dict[Path, Path] = {}
    for f in files[:30]:  # 10 speakers x 3 utt degraded channels
        wav, sr = sf.read(str(f), dtype="float32")
        if wav.ndim > 1:
            wav = np.mean(wav, axis=1)
        # Phone-band 8 kHz resample roundtrip
        t_8k = torchaudio.functional.resample(torch.from_numpy(wav), sr, 8000)
        t_16k = torchaudio.functional.resample(t_8k, 8000, 16000).numpy()
        p_out = tmp_dir / f"phone_{f.name}"
        sf.write(str(p_out), np.clip(t_16k, -1.0, 1.0), 16000)
        phone_map[f] = p_out

        # ~10 dB SNR additive noise
        rms_sig = float(np.sqrt(np.mean(np.square(wav)))) or 0.1
        noise = rng.normal(0.0, rms_sig / (10.0 ** (10.0 / 20.0)), size=wav.shape).astype(np.float32)
        n_out = tmp_dir / f"noise_{f.name}"
        sf.write(str(n_out), np.clip(wav + noise, -1.0, 1.0), sr)
        noise_map[f] = n_out

    ecapa = ECAPASimilarityScorer(local_files_only=True)
    wavlm = SpeakerSimilarityScorer(local_files_only=True)

    results: Dict[str, Any] = {}
    for name, scorer in (("ecapa", ecapa), ("wavlm", wavlm)):
        # Precompute clean, phone, noise embeddings
        emb_clean = {f: scorer.extract_embedding(f) for f in files[:30]}
        emb_phone = {f: scorer.extract_embedding(p) for f, p in phone_map.items()}
        emb_noise = {f: scorer.extract_embedding(n) for f, n in noise_map.items()}

        phone_same, phone_diff = [], []
        noise_same, noise_diff = [], []
        f_list = list(emb_clean.keys())
        for i, fa in enumerate(f_list):
            spk_a = fa.name.split("_")[0]
            for j in range(i + 1, len(f_list)):
                fb = f_list[j]
                spk_b = fb.name.split("_")[0]
                s_p = float(torch.nn.functional.cosine_similarity(emb_clean[fa].unsqueeze(0), emb_phone[fb].unsqueeze(0)).item())
                s_n = float(torch.nn.functional.cosine_similarity(emb_clean[fa].unsqueeze(0), emb_noise[fb].unsqueeze(0)).item())
                if spk_a == spk_b:
                    phone_same.append(s_p)
                    noise_same.append(s_n)
                else:
                    phone_diff.append(s_p)
                    noise_diff.append(s_n)

        # Synthetic impostors (Kokoro TTS if present)
        tts_scores = []
        kokoro = Path("test_samples/reference_1.wav")
        if kokoro.is_file():
            k_emb = scorer.extract_embedding(kokoro)
            for fa in f_list:
                tts_scores.append(float(torch.nn.functional.cosine_similarity(k_emb.unsqueeze(0), emb_clean[fa].unsqueeze(0)).item()))

        results[name] = {
            "clean_vs_phone_8khz": _compute_roc_eer(phone_same, phone_diff),
            "clean_vs_noise_10db": _compute_roc_eer(noise_same, noise_diff),
            "kokoro_tts_impostors_max": round(max(tts_scores), 4) if tts_scores else None,
        }

    del ecapa, wavlm
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


if __name__ == "__main__":
    print(json.dumps(run_hard_calibration(), indent=2))
