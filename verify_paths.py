import os

audio_path = r"D:\Claude\VOXORA\test_samples\librispeech\reference.wav"
transcript_path = r"D:\Claude\VOXORA\test_samples\librispeech\transcript.txt"

print(f"Audio exists: {os.path.exists(audio_path)}")
print(f"Transcript exists: {os.path.exists(transcript_path)}")