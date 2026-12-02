import soundfile as sf
import os

audio_path = r"D:\Claude\VOXORA\test_samples\librispeech\reference.wav"

# Check file existence
if not os.path.exists(audio_path):
    print(f"Error: Audio file not found at {audio_path}")
    exit(1)

# Read audio metadata
info = sf.info(audio_path)
print(f"\nAudio File Verification\n{audio_path}\n")
print(f"Exists: {os.path.exists(audio_path)}")
print(f"File size: {os.path.getsize(audio_path)} bytes")
print(f"Sample rate: {info.samplerate} Hz")
print(f"Channels: {info.channels}")
print(f"Subtype: {info.subtype}")
print(f"Duration: {info.duration:.2f} seconds")

# Read transcript
transcript_path = r"D:\Claude\VOXORA\test_samples\librispeech\transcript.txt"
with open(transcript_path, "r", encoding="utf-8") as f:
    transcript = f.read().strip()
print(f"\nTranscript:\n{transcript}")