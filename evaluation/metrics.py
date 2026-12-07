"""Unified VOXORA evaluation metrics: ECAPA/WavLM similarity, WER/CER, RTF/TTFA, Audio QC."""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, Optional, Tuple, Union
import unicodedata

import jiwer
import numpy as np
import soundfile as sf
import torch
import torch.nn.functional as F
import torchaudio

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from engine.audio.qc import AudioQCResult, check_enrollment_quality, compute_audio_qc
from evaluation.speaker_sim import SpeakerSimilarityScorer

# Calibrated thresholds from 20 LibriSpeech dev-clean speakers (EXP_001_002_RESCORE_v2.md)
THRESHOLDS = {
    "ecapa": {"eer": 0.4979, "far_1pct": 0.3832},
    "wavlm": {"eer": 0.9033, "far_1pct": 0.9331},
}

_PUNCT_KEEP_TAMIL_RE = re.compile(r"[^\w\s\u0B80-\u0BFF]", flags=re.UNICODE)


def normalize_eval_text(text: str) -> str:
    """Unicode-NFKC normalize and strip punctuation while preserving Tamil combining marks."""
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = _PUNCT_KEEP_TAMIL_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def compute_text_accuracy(reference: str, hypothesis: str) -> Dict[str, float]:
    """Compute normalized WER and CER for English, Tamil, or mixed text."""
    ref = normalize_eval_text(reference)
    hyp = normalize_eval_text(hypothesis)
    if not ref:
        return {"wer": 0.0 if not hyp else 1.0, "cer": 0.0 if not hyp else 1.0}
    if not hyp:
        return {"wer": 1.0, "cer": 1.0}
    wer = float(jiwer.wer(ref, hyp))
    cer = float(jiwer.cer(ref, hyp))
    return {"wer": round(wer, 4), "cer": round(cer, 4)}


def compute_speed_metrics(
    gen_time_s: float,
    audio_duration_s: float,
    prompt_time_s: float = 0.0,
    ttfa_s: Optional[float] = None,
) -> Dict[str, float]:
    """Compute RTF and TTFA metrics."""
    dur = max(float(audio_duration_s), 1e-6)
    total_time = float(gen_time_s) + float(prompt_time_s)
    measured_ttfa = float(ttfa_s) if ttfa_s is not None else total_time
    return {
        "prompt_time_s": round(float(prompt_time_s), 4),
        "gen_time_s": round(float(gen_time_s), 4),
        "total_time_s": round(total_time, 4),
        "audio_duration_s": round(dur, 4),
        "rtf_gen": round(float(gen_time_s) / dur, 4),
        "rtf_total": round(total_time / dur, 4),
        "ttfa_s": round(measured_ttfa, 4),
    }


class ECAPASimilarityScorer:
    """SpeechBrain ECAPA-TDNN speaker similarity scorer (uses LocalStrategy.COPY on Windows)."""

    DEFAULT_SOURCE = "speechbrain/spkrec-ecapa-voxceleb"

    def __init__(
        self,
        source: str = DEFAULT_SOURCE,
        savedir: Union[str, Path] = "models/speechbrain_ecapa",
        device: Optional[str] = None,
        local_files_only: bool = False,
    ) -> None:
        from speechbrain.inference.speaker import EncoderClassifier
        from speechbrain.utils.fetching import LocalStrategy

        if device is None:
            device = "cuda:0" if torch.cuda.is_available() else "cpu"
        self.device = device
        effective_source = (
            str(savedir)
            if (local_files_only or Path(savedir, "hyperparams.yaml").is_file())
            else source
        )
        self.classifier = EncoderClassifier.from_hparams(
            source=effective_source,
            savedir=str(savedir),
            run_opts={"device": device},
            local_strategy=LocalStrategy.COPY,
        )

    @torch.no_grad()
    def extract_embedding(self, audio_path: Union[str, Path]) -> torch.Tensor:
        wav, sr = sf.read(str(audio_path), dtype="float32")
        if wav.ndim > 1:
            wav = np.mean(wav, axis=1)
        tensor = torch.from_numpy(wav)
        if sr != 16000:
            tensor = torchaudio.functional.resample(tensor, orig_freq=sr, new_freq=16000)
        emb = self.classifier.encode_batch(tensor.unsqueeze(0).to(self.device))
        emb = F.normalize(emb.squeeze(), p=2, dim=-1)
        return emb

    def cosine_similarity(self, audio_a: Union[str, Path], audio_b: Union[str, Path]) -> float:
        emb_a = self.extract_embedding(audio_a)
        emb_b = self.extract_embedding(audio_b)
        return float(F.cosine_similarity(emb_a.unsqueeze(0), emb_b.unsqueeze(0), dim=-1).item())


class EvaluationScorecard:
    """Unified runner combining primary/secondary similarity, WER/CER, speed, and QC."""

    def __init__(
        self,
        primary_metric: Optional[str] = None,
        device: Optional[str] = None,
        local_files_only: bool = True,
    ) -> None:
        self.primary_metric = (
            primary_metric or os.getenv("VOXORA_DEFAULT_SIM_METRIC", "ecapa")
        ).lower()
        self.device = device or ("cuda:0" if torch.cuda.is_available() else "cpu")
        self.local_files_only = local_files_only
        self._ecapa: Optional[ECAPASimilarityScorer] = None
        self._wavlm: Optional[SpeakerSimilarityScorer] = None

    def score_similarity(
        self, ref_audio: Union[str, Path], gen_audio: Union[str, Path]
    ) -> Dict[str, Any]:
        if self._ecapa is None:
            self._ecapa = ECAPASimilarityScorer(
                device=self.device, local_files_only=self.local_files_only
            )
        if self._wavlm is None:
            self._wavlm = SpeakerSimilarityScorer(
                device=self.device, local_files_only=self.local_files_only
            )
        ecapa_sim = round(self._ecapa.cosine_similarity(ref_audio, gen_audio), 4)
        wavlm_sim = round(self._wavlm.cosine_similarity(ref_audio, gen_audio), 4)
        primary_val = ecapa_sim if self.primary_metric == "ecapa" else wavlm_sim
        thresh = THRESHOLDS["ecapa" if self.primary_metric == "ecapa" else "wavlm"]["far_1pct"]
        return {
            "primary_metric": self.primary_metric,
            "primary_score": primary_val,
            "primary_far_1pct_threshold": thresh,
            "passes_far_1pct": primary_val >= thresh,
            "ecapa_sim": ecapa_sim,
            "wavlm_sim": wavlm_sim,
        }

    def evaluate_pair(
        self,
        ref_audio: Union[str, Path],
        gen_audio: Union[str, Path],
        target_text: Optional[str] = None,
        asr_hypothesis: Optional[str] = None,
        gen_time_s: Optional[float] = None,
        prompt_time_s: float = 0.0,
        ttfa_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        qc_gen = compute_audio_qc(gen_audio)
        result: Dict[str, Any] = {
            "similarity": self.score_similarity(ref_audio, gen_audio),
            "audio_qc": qc_gen.to_dict(),
        }
        if target_text is not None and asr_hypothesis is not None:
            result["text_accuracy"] = compute_text_accuracy(target_text, asr_hypothesis)
        if gen_time_s is not None:
            result["speed"] = compute_speed_metrics(
                gen_time_s=gen_time_s,
                audio_duration_s=qc_gen.duration_s,
                prompt_time_s=prompt_time_s,
                ttfa_s=ttfa_s,
            )
        return result


__all__ = [
    "AudioQCResult",
    "ECAPASimilarityScorer",
    "EvaluationScorecard",
    "SpeakerSimilarityScorer",
    "THRESHOLDS",
    "check_enrollment_quality",
    "compute_audio_qc",
    "compute_speed_metrics",
    "compute_text_accuracy",
    "normalize_eval_text",
]
