# Step 15: VOXORA Implementation Plan & Early QA Strategy

## 1. Existing Project Assessment

- **Primary Model**: OmniVoice v0.2.1 stored in `models/OmniVoice` (**Verified**).
- **Preserved Artifacts**: `tamil_clone_001.wav`, `tamil_experiment_001.json`, and evaluation reports in `outputs/omnivoice` and `outputs/step12` (**Verified**).
- **Reference Audio**: Librispeech test samples in `test_samples/librispeech` and temporary files in `tmp` (**Verified**).
- **Python Environment**: **Python 3.11.9** at `D:\Claude\VOXORA\.venv\Scripts\python.exe` (**Verified** via interpreter version inspection; future compatibility requirements may include newer Python versions, but 3.11.9 is the active verified environment).
- **Hardware Constraints**: NVIDIA RTX 4050 Laptop GPU (6GB VRAM total), requiring strict enforcement of the 5.5 GB device-wide VRAM policy threshold via `ResourceMonitor` (**Verified / Policy Threshold**).
- **Design Alignment**: Step 14 design documents (`docs/STEP_14_CORE_ENGINE_DESIGN.md` and `docs/STEP_14_CORE_ENGINE_DESIGN.json`) are fully approved, specifying adapter patterns, audio contracts (24kHz WAV, mono, PCM_16), canonical JSON configuration hashing, consent revocation workflow, and strict unsupported parameter rejection (`speed`, `emotion` raising `InvalidInputError`) (**Verified**).

---

## 2. Proposed Implementation Architecture & Privacy-First Data Lifecycle

The VOXORA Core Voice Engine follows a modular provider-independent architecture:

1. **VoiceProvider (Abstract Base Class)** (**Verified Design**):
   - Defines mandatory uniform methods: `synthesize()`, `get_supported_languages()`, and `supports_streaming()`.
   - Ensures provider independence across different backend voice models.

2. **OmniVoiceAdapter** (**Planned Workflow**):
   - Implements `VoiceProvider` for OmniVoice v0.2.1.
   - Enforces input parameter validation: explicitly checks presence and non-null status of `speed` and `emotion` (including falsy values like `0`, `0.0`, and `""`), raising `InvalidInputError` when supplied.
   - Integrates `ResourceMonitor` checks prior to model instantiation.
   - Implements planned CUDA OOM recovery: catches `RuntimeError` for CUDA OOM, purges model/tokenizer references, calls `torch.cuda.empty_cache()`, and attempts CPU fallback. (Note: GPU memory release is not guaranteed due to potential outstanding references or external GPU processes).
   - **REST Synthesis Only**: Initial implementation targets standard REST-based synchronous synthesis returning completed WAV payloads. OmniVoice streaming support is unverified; WebSocket audio streaming is deferred.

3. **ResourceMonitor** (**Planned Workflow**):
   - Centralized singleton/utility for GPU memory management.
   - Queries absolute device-wide physical VRAM via `torch.cuda.mem_get_info()`.
   - Enforces the 5.5 GB policy threshold (`Total - Free > 5.5 GB` triggers initial CPU loading or fallback).
   - Collects `torch.cuda.memory_allocated()` and `torch.cuda.memory_reserved()` purely as diagnostic metrics for profiling activations.

4. **Voice Profile Manager (VPM) & Privacy-First Lifecycle** (**Planned / Privacy Design**):
   - **Storage & Retention**: Reference audio files used for zero-shot voice cloning are temporarily staged during enrollment and securely stored in restricted local profile storage directories to support repeated synthesis requests without re-enrollment.
   - **Access Control**: File system permissions and API access scopes restrict reference audio access strictly to authorized VPM routines.
   - **Consent Verification**: Prior to any synthesis request, the VPM explicitly verifies that active user consent status is recorded for the specified `voice_profile_id`. If consent is missing or revoked, synthesis is blocked and `ConsentRevokedError` is raised.
   - **Revocation & Deletion Workflow**: When consent is revoked, the VPM executes an immediate deletion routine that permanently removes raw reference audio files and derived speaker embeddings from disk.
   - **Audit Log Retention**: Following deletion of reference audio and embeddings, an immutable SHA-256 hash of the enrollment audio (`reference_audio_hash`) is permanently retained in the compliance audit log to maintain identity lineage without preserving raw biometric source material.
   - **Placeholder Note**: The SHA-256 value `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` represents an empty byte sequence placeholder (`SHA-256("")`) for schema demonstration.

5. **Audio Contract Pipeline** (**Verified Design**):
   - Standardizes all output audio to **24kHz, single-channel mono, signed 16-bit PCM (PCM_16) WAV format**.
   - Pipeline stages: (1) Resample to 24000 Hz, (2) Downmix to mono, (3) Quantize float to signed 16-bit PCM.

6. **API Gateway & Communication Protocols** (**Planned Architecture**):
   - **REST API**: Standard protocol for ordinary synchronous synthesis requests and voice profile management.
   - **WebSockets**: Reserved strictly for non-audio communication (such as asynchronous job status updates, health checks, or control signaling). WebSocket-based *audio streaming* is explicitly deferred until a provider demonstrates verified streaming support.
   - **Latency Policy**: No low-latency or real-time performance claims are made without empirical measurements on target hardware.

7. **Reproducibility & Hashing Engine** (**Verified Design**):
   - **Composite Integrity Hash**: `SHA-256(canonical_json_payload)` where canonical JSON uses sorted keys and compact separators (`json.dumps(..., sort_keys=True, separators=(',', ':'))`).
   - Distinct Hash Fields: `config_hash`, `reference_audio_hash`, and `output_audio_hash` are stored separately in audit logs.
   - Comparison: Bit-exact SHA-256 for intra-system same hardware (FP16); perceptual metrics (Whisper WER, ECAPA-TDNN Cosine Similarity, STOI) for cross-hardware / CPU-GPU comparison.

---

## 3. Early QA Checklist & Testing Strategy

Rather than claiming blanket 100% unit test coverage, testing is categorized into distinct execution tiers with specific validation expectations:

### 3.1 Automated Unit Tests (Mocked / Isolated)
- **Input Validation**: Test text boundary enforcement (rejecting empty text or text > 500 characters, raising `InvalidInputError`).
- **Parameter Rejection**: Test that supplying `speed` or `emotion` with any non-null value (including falsy values like `0`, `0.0`, or `""`) correctly raises `InvalidInputError`.
- **Consent Verification & Revocation**: Test VPM consent lookup logic and revocation deletion triggers.
- **Resource Monitor Policy**: Test threshold evaluation (`Total - Free > 5.5 GB`) using mocked `torch.cuda.mem_get_info()` outputs.
- **Audio Contract**: Test normalization math and WAV header formatting for 24kHz mono PCM_16 output.
- **Reproducibility Hashing**: Test canonical JSON serialization and SHA-256 composite hash generation against known test vectors.
- **Error Handling**: Verify correct exception taxonomy (`InvalidInputError`, `ResourceExhaustedError`, `ConsentRevokedError`, `ModelLoadingError`).

### 3.2 Integration Tests (Component Wiring)
- Test end-to-end request lifecycle from API Gateway through preprocessor, adapter interface, and audio contract normalizer using mocked provider backends.

### 3.3 Hardware-Dependent Runtime Tests (Empirical / Unverified Until Execution)
- **GPU Inference & VRAM Profiling**: Execute benchmarks on the NVIDIA RTX 4050 GPU (6GB VRAM) to measure actual VRAM footprint, FP16 precision behavior, and threshold enforcement.
- **OOM Recovery Validation**: Test physical CUDA OutOfMemory exception catching, reference purging, `torch.cuda.empty_cache()`, and CPU fallback.
- **Language Validation**: Empirical testing of English and Tamil generation quality.

*Note: No tests are claimed as passed until executed in an approved implementation phase with available result artifacts.*

---

## 4. Error Handling Plan

- **`InvalidInputError`**: Raised when input text is out of bounds, language is unsupported, voice profile ID is missing/invalid, or unsupported parameters (`speed`, `emotion`) are supplied with non-null values.
- **`ResourceExhaustedError`**: Raised when system resources (VRAM/RAM) are exhausted and CPU fallback fails or is unavailable.
- **`ConsentRevokedError`**: Raised when attempting to synthesize voice using a profile whose consent has been revoked.
- **`ModelLoadingError`**: Raised when model weights fail to load from disk or encounter corruption/incompatibility.

---

## 5. Implementation Roadmap

- **Phase 1: Core Abstraction & Interfaces**
  - Implement `VoiceProvider` abstract base class and exception definitions (`InvalidInputError`, `ResourceExhaustedError`, `ConsentRevokedError`, `ModelLoadingError`).
- **Phase 2: Resource Monitor & Audio Contract**
  - Implement centralized `ResourceMonitor` with `torch.cuda.mem_get_info()` integration and 5.5 GB threshold enforcement.
  - Implement `AudioContract` normalization utilities (24kHz, mono, PCM_16).
- **Phase 3: Voice Profile Manager & Consent**
  - Implement VPM storage, reference audio hashing, and secure revocation workflows.
- **Phase 4: OmniVoice Adapter & OOM Recovery**
  - Implement `OmniVoiceAdapter` wrapping OmniVoice v0.2.1, parameter validation, and OOM recovery handling.
- **Phase 5: API Gateway & Reproducibility Hashing**
  - Implement REST API contracts, canonical JSON serialization, and composite integrity hashing.
- **Phase 6: Integration & Empirical Validation**
  - Execute test suites, evaluate against `tamil_experiment_001.json`, and perform hardware runtime validation.

---

## 6. Pending Runtime Validations

The following items remain **UNVERIFIED / PENDING** until empirical runtime execution (to be performed only after explicit user approval of implementation phases):
1. OmniVoice native model sample rate and output characteristics.
2. OmniVoice speaker embedding extraction and reuse API availability.
3. OmniVoice CPU inference compatibility and performance.
4. Cross-lingual speech quality and stability for Tamil language synthesis.
5. Exact VRAM memory release behavior under physical CUDA OOM recovery.
6. Real-time streaming performance (audio streaming deferred).

---

## 7. Summary of Readiness & Approval Gates

- **Ready**: Complete architectural design, privacy-first data lifecycle, protocol separation (REST vs WebSockets), test tier definitions, and implementation roadmap.
- **Unverified**: Empirical model inference, native sample rates, CPU inference compatibility, and cross-lingual runtime behavior.
- **Approval Gate**: **STOP**. No implementation code will be written, no packages installed, and no inference executed until the user explicitly reviews and approves this implementation plan.
