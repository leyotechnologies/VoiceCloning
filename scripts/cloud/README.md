# Cloud GPU Benchmark Scripts (Colab / Kaggle — `T4.7`)

Use [benchmark_gpu.py](benchmark_gpu.py) on Google Colab or Kaggle (T4 / L4 / A100) to compare VOXORA RTF and VRAM scaling on larger GPUs.

## Quick Run (Colab / Kaggle)
```bash
git clone https://github.com/leyotechnologies/VoiceCloning.git
cd VoiceCloning
pip install -r requirements.txt
python scripts/cloud/benchmark_gpu.py --model k2-fsa/OmniVoice --ref test_samples/librispeech/reference.wav
```
