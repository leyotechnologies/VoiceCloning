"""Run reproducible WS6/T2.8 experiments (exp_004, exp_006, exp_008, multilingual smoke) sequentially on 6 GB GPU."""

from __future__ import annotations

import gc
import json
from pathlib import Path
import sys
import time
from typing import Any, Dict, List

import numpy as np
import soundfile as sf
import torch
import torchaudio

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from omnivoice import OmniVoice
from engine.language import preprocess_for_synthesis
from evaluation.metrics import ECAPASimilarityScorer, SpeakerSimilarityScorer, compute_text_accuracy
from evaluation.naturalness import score_acoustic_naturalness
from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor


def _build_ref_clips(out_dir: Path) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    # Concatenate cached dev-clean speaker 1272 utterances so we have 5s, 10s, 20s, 30s real reference clips
    spk_files = sorted(Path("data/librispeech_dev_clean_20").glob("1272_*.wav"))
    chunks = []
    sr = 16000
    for f in spk_files:
        w, s = sf.read(str(f), dtype="float32")
        if w.ndim > 1:
            w = np.mean(w, axis=1)
        chunks.append(w)
        sr = s
    full = np.concatenate(chunks + chunks)  # > 30s clean real audio from same speaker
    ref_paths: Dict[str, str] = {}
    for sec in (5, 10, 20, 30):
        p = out_dir / f"ref_1272_{sec}s.wav"
        sf.write(str(p), full[: int(sec * sr)], sr)
        ref_paths[f"{sec}s"] = str(p)

    # Use test_samples/librispeech/reference.wav for clean vs noise vs phone-band (exp_006)
    clean_base = Path("test_samples/librispeech/reference.wav")
    w_clean, s_clean = sf.read(str(clean_base), dtype="float32")
    if w_clean.ndim > 1:
        w_clean = np.mean(w_clean, axis=1)
    rng = np.random.default_rng(7)
    rms = float(np.sqrt(np.mean(np.square(w_clean)))) or 0.1
    noise = rng.normal(0.0, rms / (10.0 ** (10.0 / 20.0)), size=w_clean.shape).astype(np.float32)
    noisy_path = out_dir / "ref_374_noise_10db.wav"
    sf.write(str(noisy_path), np.clip(w_clean + noise, -1.0, 1.0), s_clean)

    w_8k = torchaudio.functional.resample(torch.from_numpy(w_clean), s_clean, 8000)
    w_phone = torchaudio.functional.resample(w_8k, 8000, s_clean).numpy()
    phone_path = out_dir / "ref_374_phone_8khz.wav"
    sf.write(str(phone_path), np.clip(w_phone, -1.0, 1.0), s_clean)

    ref_text_374 = Path("test_samples/librispeech/transcript.txt").read_text(encoding="utf-8").strip().lower()
    return {
        "lengths_1272": ref_paths,
        "base_374_clean": str(clean_base),
        "base_374_noise": str(noisy_path),
        "base_374_phone": str(phone_path),
        "ref_text_374": ref_text_374,
    }


def main() -> None:
    out_dir = Path("outputs/eval_tmp/ws6")
    refs = _build_ref_clips(out_dir)

    # Phase 1: Generate all WAVs with OmniVoice in float16 inference_mode, then unload OmniVoice
    print("Loading OmniVoice...")
    model = OmniVoice.from_pretrained("models/OmniVoice", torch_dtype=torch.float16, device_map="cuda:0")
    specs: List[Dict[str, Any]] = []

    en_text = "Technology is changing the way we communicate, learn, and explore the world."
    # exp_004: Reference length 5, 10, 20, 30 s
    for label, ref_path in refs["lengths_1272"].items():
        specs.append({"exp": "exp_004_ref_len", "label": label, "ref": ref_path, "ref_text": None, "text": en_text, "lang": "English", "asr_lang": "english"})

    # exp_006: Clean vs 10dB Noise vs 8kHz Phone-band (3 seeds)
    for cond, rpath in (("clean", refs["base_374_clean"]), ("noise_10db", refs["base_374_noise"]), ("phone_8khz", refs["base_374_phone"])):
        specs.append({"exp": "exp_006_ref_quality", "label": cond, "ref": rpath, "ref_text": refs["ref_text_374"], "text": en_text, "lang": "English", "asr_lang": "english"})

    # exp_008: Text front-end ablation (Raw vs Normalized EN & Tanglish)
    raw_en = "Dr. Kumar paid Rs. 1,250 on 07/12/2026 for 15 kg rice."
    norm_en, _ = preprocess_for_synthesis(raw_en, language="en", normalize=True)
    specs.append({"exp": "exp_008_ablation", "label": "en_raw", "ref": refs["base_374_clean"], "ref_text": refs["ref_text_374"], "text": raw_en, "eval_ref": norm_en, "lang": "English", "asr_lang": "english"})
    specs.append({"exp": "exp_008_ablation", "label": "en_normalized", "ref": refs["base_374_clean"], "ref_text": refs["ref_text_374"], "text": norm_en, "eval_ref": norm_en, "lang": "English", "asr_lang": "english"})

    # T2.8: Extra-language smoke test (Tamil, Hindi, Spanish)
    for code, ov_lang, asr_lang, txt in (
        ("ta", "Tamil", "tamil", "வணக்கம், இன்று நாம் குரல் தொழில்நுட்பம் பற்றி பேசுவோம்."),
        ("hi", "Hindi", "hindi", "नमस्ते, आज हम नई आवाज़ तकनीक के बारे में बात करेंगे।"),
        ("es", "Spanish", "spanish", "Hola, hoy vamos a probar la síntesis de voz multilingüe."),
    ):
        specs.append({"exp": "t2_8_multilang", "label": code, "ref": refs["base_374_clean"], "ref_text": refs["ref_text_374"], "text": txt, "lang": ov_lang, "asr_lang": asr_lang})

    records: List[Dict[str, Any]] = []
    with torch.inference_mode():
        prompt_cache: Dict[str, Any] = {}
        for idx, sp in enumerate(specs):
            torch.manual_seed(42)
            rpath = sp["ref"]
            if rpath not in prompt_cache:
                t_p0 = time.perf_counter()
                prompt_cache[rpath] = model.create_voice_clone_prompt(ref_audio=rpath, ref_text=sp["ref_text"], preprocess_prompt=True)
                p_time = time.perf_counter() - t_p0
                if getattr(model, "_asr_pipe", None) is not None:
                    model._asr_pipe = None
                    torch.cuda.empty_cache()
            else:
                p_time = 0.0

            t_g0 = time.perf_counter()
            audio = model.generate(text=sp["text"], voice_clone_prompt=prompt_cache[rpath], language=sp["lang"], num_step=24, guidance_scale=2.0)
            gen_s = time.perf_counter() - t_g0
            out_wav = out_dir / f"{sp['exp']}_{sp['label']}.wav"
            sf.write(str(out_wav), audio[0], 24000)
            records.append({**sp, "wav_path": str(out_wav), "prompt_s": round(p_time, 3), "gen_s": round(gen_s, 3), "audio_dur_s": round(len(audio[0]) / 24000.0, 3)})

    del model, prompt_cache
    gc.collect()
    torch.cuda.empty_cache()

    # Phase 2: Score speaker similarity (ECAPA + WavLM-SV) + acoustic naturalness
    print("Scoring speaker similarity...")
    ecapa = ECAPASimilarityScorer(local_files_only=True)
    wavlm = SpeakerSimilarityScorer(local_files_only=True)
    for rec in records:
        rec["ecapa_sim"] = round(ecapa.cosine_similarity(rec["ref"], rec["wav_path"]), 4)
        rec["wavlm_sim"] = round(wavlm.cosine_similarity(rec["ref"], rec["wav_path"]), 4)
        rec["naturalness_proxy"] = score_acoustic_naturalness(rec["wav_path"])["proxy_mos"]
    del ecapa, wavlm
    gc.collect()
    torch.cuda.empty_cache()

    # Phase 3: Score WER/CER via Whisper large-v3
    print("Scoring ASR WER/CER with openai/whisper-large-v3...")
    proc = AutoProcessor.from_pretrained("openai/whisper-large-v3", local_files_only=True)
    asr = AutoModelForSpeechSeq2Seq.from_pretrained("openai/whisper-large-v3", dtype=torch.float16, local_files_only=True).to("cuda:0")
    for rec in records:
        wav, sr = sf.read(rec["wav_path"], dtype="float32")
        wav16 = torchaudio.functional.resample(torch.from_numpy(wav), sr, 16000).numpy()
        inputs = proc(wav16, sampling_rate=16000, return_tensors="pt").to("cuda:0", dtype=torch.float16)
        forced = proc.get_decoder_prompt_ids(language=rec["asr_lang"], task="transcribe")
        with torch.inference_mode():
            pred = asr.generate(**inputs, forced_decoder_ids=forced, max_new_tokens=200)
        hyp = proc.batch_decode(pred, skip_special_tokens=True)[0].strip()
        target = rec.get("eval_ref") or rec["text"]
        acc = compute_text_accuracy(target, hyp)
        rec["asr_text"] = hyp
        rec["wer"] = acc["wer"]
        rec["cer"] = acc["cer"]

    out_json = Path("docs/experiments/ws6_results.json")
    out_json.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {len(records)} experiment runs to {out_json}.")


if __name__ == "__main__":
    main()
