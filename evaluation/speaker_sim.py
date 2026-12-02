"""Pretrained speaker-verification similarity wrapper using microsoft/wavlm-base-plus-sv."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Union

import numpy as np
import soundfile as sf
import torch
import torch.nn.functional as F
import torchaudio
from transformers import Wav2Vec2FeatureExtractor, WavLMForXVector

DEFAULT_MODEL_ID = "microsoft/wavlm-base-plus-sv"
TARGET_SAMPLE_RATE = 16000


class SpeakerSimilarityScorer:
    """Computes cosine similarity between speech waveforms using WavLM-Base-Plus-SV."""

    def __init__(
        self,
        model_id: str = DEFAULT_MODEL_ID,
        device: Optional[str] = None,
        local_files_only: bool = False,
    ) -> None:
        if device is None:
            device = "cuda:0" if torch.cuda.is_available() else "cpu"
        self.device = torch.device(device)
        self.model_id = model_id
        self.feature_extractor = Wav2Vec2FeatureExtractor.from_pretrained(
            model_id, local_files_only=local_files_only
        )
        self.model = (
            WavLMForXVector.from_pretrained(model_id, local_files_only=local_files_only)
            .to(self.device)
            .eval()
        )

    @staticmethod
    def load_audio_16k(audio_path: Union[str, Path]) -> np.ndarray:
        """Load audio file as mono float32 numpy array resampled to 16 kHz."""
        waveform, sr = sf.read(str(audio_path), dtype="float32")
        if waveform.ndim > 1:
            waveform = np.mean(waveform, axis=1)
        if sr != TARGET_SAMPLE_RATE:
            tensor = torch.from_numpy(waveform)
            waveform = torchaudio.functional.resample(
                tensor, orig_freq=sr, new_freq=TARGET_SAMPLE_RATE
            ).numpy()
        return waveform

    @torch.no_grad()
    def extract_embedding_from_array(
        self, waveform: np.ndarray, sample_rate: int = TARGET_SAMPLE_RATE
    ) -> torch.Tensor:
        """Return L2-normalized x-vector speaker embedding from an in-memory waveform."""
        if waveform.ndim > 1:
            waveform = np.mean(waveform, axis=1)
        if waveform.dtype != np.float32:
            waveform = waveform.astype(np.float32)
        if sample_rate != TARGET_SAMPLE_RATE:
            tensor = torch.from_numpy(waveform)
            waveform = torchaudio.functional.resample(
                tensor, orig_freq=sample_rate, new_freq=TARGET_SAMPLE_RATE
            ).numpy()
        inputs = self.feature_extractor(
            [waveform],
            sampling_rate=TARGET_SAMPLE_RATE,
            padding=True,
            return_tensors="pt",
        )
        inputs = {k: v.to(self.device) for k, v in inputs.items()}
        outputs = self.model(**inputs)
        embeddings = F.normalize(outputs.embeddings, p=2, dim=-1)
        return embeddings[0]

    @torch.no_grad()
    def extract_embedding(self, audio_path: Union[str, Path]) -> torch.Tensor:
        """Return L2-normalized x-vector speaker embedding for an audio file."""
        waveform = self.load_audio_16k(audio_path)
        return self.extract_embedding_from_array(waveform, TARGET_SAMPLE_RATE)

    def cosine_similarity(
        self, audio_a: Union[str, Path], audio_b: Union[str, Path]
    ) -> float:
        """Compute cosine similarity between two audio files."""
        emb_a = self.extract_embedding(audio_a)
        emb_b = self.extract_embedding(audio_b)
        return float(F.cosine_similarity(emb_a.unsqueeze(0), emb_b.unsqueeze(0), dim=-1).item())
