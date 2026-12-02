import os
import json
import io
import soundfile as sf
import datasets
from datasets import load_dataset

out_dir = r"D:\Claude\VOXORA\test_samples\librispeech"
os.makedirs(out_dir, exist_ok=True)

print("Loading dataset without automatic audio decoding...")
ds = load_dataset("openslr/librispeech_asr", "clean", split="train.100", streaming=True)
ds = ds.cast_column("audio", datasets.Audio(decode=False))

selected_sample = None
target_duration_min = 10.0
target_duration_max = 20.0

print("Searching for a 10-20s sample...")
for i, sample in enumerate(ds):
    audio_info = sample["audio"]
    # Decode manually using soundfile from bytes
    audio_bytes = audio_info["bytes"]
    data, sr = sf.read(io.BytesIO(audio_bytes))
    duration = len(data) / sr

    if target_duration_min <= duration <= target_duration_max:
        selected_sample = {
            "data": data,
            "sr": sr,
            "duration": duration,
            "text": sample["text"],
            "speaker_id": sample["speaker_id"],
            "id": sample["id"]
        }
        print(f"Found ideal sample #{i}: ID={sample['id']}, Speaker={sample['speaker_id']}, Duration={duration:.2f}s")
        break

    if i > 200:
        break

if not selected_sample:
    print("No sample >10s in first 200. Finding longest sample >= 5s...")
    ds = load_dataset("openslr/librispeech_asr", "clean", split="train.100", streaming=True)
    ds = ds.cast_column("audio", datasets.Audio(decode=False))
    longest = None
    max_d = 0.0
    for i, sample in enumerate(ds):
        audio_bytes = sample["audio"]["bytes"]
        data, sr = sf.read(io.BytesIO(audio_bytes))
        duration = len(data) / sr
        if duration > max_d:
            max_d = duration
            longest = {
                "data": data,
                "sr": sr,
                "duration": duration,
                "text": sample["text"],
                "speaker_id": sample["speaker_id"],
                "id": sample["id"]
            }
        if i > 50:
            break
    selected_sample = longest

if selected_sample:
    # Save reference.wav
    audio_path = os.path.join(out_dir, "reference.wav")
    sf.write(audio_path, selected_sample["data"], selected_sample["sr"])
    print(f"\nSaved audio: {audio_path}")

    # Save transcript.txt
    transcript_path = os.path.join(out_dir, "transcript.txt")
    with open(transcript_path, "w", encoding="utf-8") as f:
        f.write(selected_sample["text"])
    print(f"Saved transcript: {transcript_path}")

    # Save metadata.json
    metadata = {
        "dataset_name": "openslr/librispeech_asr",
        "configuration": "clean",
        "split": "train.100",
        "speaker_id": selected_sample["speaker_id"],
        "original_audio_id": selected_sample["id"],
        "original_transcript": selected_sample["text"],
        "duration_seconds": round(selected_sample["duration"], 2),
        "sample_rate": selected_sample["sr"],
        "license_attribution": "CC BY 4.0 (LibriSpeech corpus - http://www.openslr.org/12)"
    }

    metadata_path = os.path.join(out_dir, "metadata.json")
    with open(metadata_path, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=4)
    print(f"Saved metadata: {metadata_path}")

    print("\n--- VERIFICATION ---")
    print(f"File exists: {os.path.exists(audio_path)}")
    print(f"WAV size: {os.path.getsize(audio_path)} bytes")
    print(f"Sample rate: {selected_sample['sr']} Hz")
    print(f"Duration: {selected_sample['duration']:.2f} s")
    print(f"Speaker ID: {selected_sample['speaker_id']}")
    print(f"Transcript: {selected_sample['text']}")
