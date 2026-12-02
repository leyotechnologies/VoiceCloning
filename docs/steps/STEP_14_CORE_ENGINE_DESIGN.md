# Step 14: VOXORA Core Voice Engine Design (Technical Cleanup)

## 1. Existing Project Assessment

The VOXORA project currently contains:
- **OmniVoice Model**: A zero-shot TTS/voice cloning model stored in `models/OmniVoice`.
- **Experiment Artifacts**: Preserved outputs (`tamil_clone_001.wav`, `tamil_experiment_001.json`, evaluation reports) in `outputs/omnivoice`.
- **Audio Samples**: Reference audio files in `test_samples/librispeech` and temporary files in `tmp`.
- **Virtual Environment**: Python 3.13 at `D:\Claude\VOXORA\.venv`.

**Key Constraints**:
- NVIDIA RTX 4050 Laptop GPU (6GB VRAM total) severely restricts active model size and concurrency.
- Existing experiments and output files must remain strictly unmodified.
- **Design-Only Scope**: No application code is modified, no model inference is run, and no packages are installed.

---

## 2. Technical Capability Classification Matrix

| Feature / Capability | Classification | Technical Evidence / Rationale |
| :--- | :--- | :--- |
| **Provider Abstraction Base (`VoiceProvider`)** | **VERIFIED (Design)** | Standard OOP interface pattern for modularity. |
| **24 kHz Mono PCM_16 Audio Contract** | **VERIFIED (Design)** | Enforced via explicit pipeline specification (Resample -> Mono -> Quantize). |
| **OmniVoice Native Sample Rate** | **UNKNOWN / PENDING** | Requires runtime inspection of model output. |
| **Speaker Embedding Generation & Reuse** | **UNVERIFIED / PENDING** | OmniVoice capability unconfirmed; treated as a planned workflow. |
| **Automatic CPU Fallback** | **PLANNED WORKFLOW** | Workflow defined; remains runtime-unverified pending compatibility tests. |
| **5.5 GB VRAM Policy Threshold** | **POLICY THRESHOLD** | Maximum permitted device-wide used VRAM under the design policy. |
| **Language Support (English, Tamil)** | **PENDING VALIDATION** | Marked pending empirical validation through the installed provider. |
| **Input Parameters (Speed, Emotion)** | **UNSUPPORTED** | Rejected with `InvalidInputError` for OmniVoice v0.2.1 adapter. |

---

## 3. Resource Monitoring & GPU Memory Policy

### 3.1 VRAM Monitoring Metrics
The `ResourceMonitor` utilizes three distinct PyTorch/CUDA metrics to inform placement decisions:
- **Device-Wide Physical Memory**: `torch.cuda.mem_get_info()` returns the absolute free and total VRAM across the entire GPU. This identifies the total memory pressure from all system processes (including VOXORA, OS, and other background tasks).
- **Process-Specific Allocated Memory**: `torch.cuda.memory_allocated()` reports the amount of VRAM currently occupied by PyTorch tensors for the active process.
- **Process-Specific Reserved Memory**: `torch.cuda.memory_reserved()` reports the total amount of VRAM currently held by the PyTorch caching allocator, including both active tensors and inactive "caching" blocks.

### 3.2 The 5.5 GB Policy Threshold
The **5.5 GB Policy Threshold** is defined as the **maximum permitted device-wide used VRAM** (Total - Free). 
- **Policy Decision**: If `(Total - Free) > 5.5 GB`, the engine will attempt initial model loading on CPU or trigger CPU fallback.
- **Diagnostic Metrics**: `memory_allocated()` and `memory_reserved()` are classified as **diagnostic metrics** used for profiling and debugging peak forward-pass activations, rather than independent threshold checks for device-wide placement.

---

## 4. Provider & Adapter Design

### 4.1 CUDA OOM Recovery Workflow
If a CUDA `OutOfMemory` error occurs during execution, the planned recovery workflow is as follows:
1. Clear all adapter references to model weights and tokenizer buffers.
2. Call `torch.cuda.empty_cache()` to signal the allocator to release unoccupied cached blocks.
3. **Recovery Limitation**: These steps **do not guarantee** a complete GPU memory release, as outstanding references in other modules, active tensors in flight, or memory pressure from non-VOXORA processes may prevent the return of VRAM to the OS.
4. **Outcome**: If sufficient memory is not reclaimed, the engine proceeds with model re-instantiation on CPU (**PLANNED / UNVERIFIED**).

### 4.2 Adapter Pseudocode (Design Only)
```python
import torch
import torchaudio
from typing import List, Dict, Any

class ResourceMonitor:
    def __init__(self, vram_max_device_used_gb: float = 5.5):
        self.max_used_bytes = int(vram_max_device_used_gb * 1024**3)

    def is_gpu_available(self) -> bool:
        if not torch.cuda.is_available():
            return False
        # Get absolute device-wide free/total memory
        free_bytes, total_bytes = torch.cuda.mem_get_info()
        device_wide_used = total_bytes - free_bytes
        
        # Diagnostic logging of process-specific metrics
        # reserved = torch.cuda.memory_reserved()
        # allocated = torch.cuda.memory_allocated()
        
        return device_wide_used < self.max_used_bytes

class OmniVoiceAdapter:
    def synthesize(self, text: str, voice_profile: Dict[str, Any], params: Dict[str, Any]) -> bytes:
        # Explicitly reject unsupported parameters (speed, emotion) when non-null
        # This includes falsy values like 0, 0.0, and ""
        unsupported = [k for k in ["speed", "emotion"] if k in params and params[k] is not None]
        if unsupported:
            raise InvalidInputError(f"Unsupported parameters: {unsupported}")
        
        # Planned OOM Recovery Workflow (Pseudocode)
        try:
            return self._run_inference(text, voice_profile)
        except RuntimeError as e:
            if "CUDA out of memory" in str(e):
                self._purge_gpu_references() # model=None, empty_cache()
                return self._run_cpu_fallback(text, voice_profile)
            raise e
```

---

## 5. Data Governance & Reproducibility

### 5.1 Consent & Audit Hashes
- **Placeholder Note**: The SHA-256 value `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` is a **placeholder** representing the hash of an empty byte sequence (`SHA-256("")`). It is used to demonstrate the schema and must be replaced with the actual hash of enrollment audio during production deployment.

### 5.2 Deterministic Configuration Hashing
To ensure bit-exact tracking of experiment inputs, the engine computes a **Composite Integrity Hash**:
1. **Payload Construction**: A JSON-compatible dictionary containing:
   - `model_version`: The specific version of the provider (e.g., "OmniVoice v0.2.1").
   - `input_text_sha256`: Hash of the raw normalized input text.
   - `generation_parameters`: Dictionary of all parameters passed to the synthesizer.
2. **Canonical Serialization**: The payload is serialized using deterministic JSON (sorted keys, no extra whitespace).
3. **Hash Calculation**: `SHA-256(canonical_json_payload)`.

**Note**: Configuration hashes, reference-audio hashes, and generated-audio hashes are stored as **distinct, separate fields** in the audit log to maintain full lineage.

---

## 6. Implementation Readiness

- **Step 14 Status**: **DESIGN APPROVED**.
- **Execution Mode**: Documentation only. 
- **Confirmation**: No application code or experiment artifacts were modified during this technical cleanup.

Co-Authored-By: Claude Opus 4.5 <noreply@anthropic.com>
