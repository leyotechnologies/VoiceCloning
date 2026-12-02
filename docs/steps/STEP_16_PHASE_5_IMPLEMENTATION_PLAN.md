# STEP 16 PHASE 5: LOAD TESTING & MONITORING INTEGRATION PLAN (FINAL REVISED)

## Executive Summary
This document outlines the final revised implementation plan for integrating `OmniVoiceAdapter` into production-like environments with controlled load testing and comprehensive monitoring. It strictly adheres to Phase 4 verified capabilities and enforces rigorous constraints regarding consent, error handling, security, and hardware testing separation.

---

## 1. API Gateway Integration
**Objective**: Expose `OmniVoiceAdapter` via standardized API endpoints with robust contract enforcement.

- **Endpoint Design**:
  - `POST /synthesize`: Accepts JSON payload containing `text`, `voice_profile_id`, and optional parameters.
  - Response: `audio/wav` binary data (24kHz mono PCM_16) or structured error JSON.
- **Contract Enforcement**:
  - Strict input validation via JSON schema (text length ≤ 500 characters as a **proposed policy limit**, non-empty, rejection of unsupported parameters `speed` and `emotion`).
  - Output conforms strictly to `AudioContract.normalize`.
- **Error Taxonomy (Machine-Readable)**:
  - `INVALID_INPUT`: Malformed text, unsupported parameters, missing reference audio.
  - `CONSENT_REQUIRED` / `CONSENT_REVOKED`: Profile authorization or consent failure.
  - `RESOURCE_EXHAUSTED`: GPU VRAM threshold exceeded (> 5.5 GB device-wide policy) or unsupported CPU fallback.
  - `MODEL_LOADING_FAILED`: Failure loading model weights from path.
  - `INFERENCE_FAILED`: Runtime failure during model generation.

---

## 2. End-to-End Consent Authorization & Revocation
**Objective**: Enforce real-time consent checks and separate authorization from data lifecycle management.

- **Interface Resolution & Evidence**:
  - Phase 4 evidence demonstrates that `OmniVoiceAdapter._run_inference` evaluates `voice_profile` dictionaries directly (e.g. checking `consent_status == "revoked"` or calling `VoiceProfileManager.is_authorized(voice_profile)`).
  - **Pending Source-Level Verification**: The exact method signature and flow linking profile IDs to dictionary structures in production are currently pending source-level verification.
  - **API Gateway Flow**: The API Gateway resolves a `voice_profile_id` by querying the persistence layer to retrieve the profile record (dictionary), validating its consent state synchronously before passing it to the adapter.
  - **Authorization Rule**: Evaluating `consent_status == "authorized"` alone is **not** treated as sufficient unless the backing implementation explicitly guarantees its authority; full authorization state validation is required.
- **Revocation & Deletion Separation**:
  - **Immediate Revocation**: Authorization status is checked dynamically per request; revocation immediately revokes synthesis capability.
  - **Data Lifecycle**: Reference audio and embedding deletion are decoupled from authorization checks. Deletion execution includes retry logic and audit trails.
  - **Deletion Failure Behavior**: If reference audio deletion fails, the profile **must** remain in an unauthorized/revoked state to prevent orphaned synthesis access.
  - **Cache Policy**: Prohibit the use of a 5-minute consent cache as an authoritative authorization source. Stale authorization is prevented by enforcing synchronous revocation checks or event-driven cache invalidation.

---

## 3. Timeouts & Latency Measurement
**Objective**: Establish empirical latency baselines before setting production timeouts.

- **Provisional Timeouts**:
  - Initial proposed timeouts (60s model loading, 30s inference) are **provisional**.
- **Empirical Baseline**:
  - Phase 4 recorded a combined loading and inference duration of 42.31s on real hardware.
  - Production timeout selection requires decoupled measurements distinguishing model loading time from inference generation time across diverse inputs.

---

## 4. Controlled Concurrency & GPU Resource Management
**Objective**: Prevent GPU resource exhaustion under load using conservative configuration.

- **Concurrency Controls**:
  - Concurrency (e.g., 4 workers) is treated as an **unvalidated proposal**.
  - Hardware validation must begin with conservative, configurable single-instance or low-concurrency settings.
  - **Automatic scaling is prohibited** until empirical VRAM behavior under load has been thoroughly measured.
- **VRAM Attribution & Monitoring**:
  - Maintain strict separation between device-wide VRAM metrics (`ResourceMonitor` / `torch.cuda.mem_get_info`) and process-specific allocator metrics. The 5.5 GB threshold is a **device-wide VRAM policy**, not a per-request memory limit.
  - **No claims of per-task GPU memory attribution** are made without direct empirical instrumentation evidence.
  - CUDA context-switch monitoring is included **only if** the selected monitoring tools natively support it.

---

## 5. Bounded OOM Recovery & Error Handling
**Objective**: Implement deterministic failure handling for GPU exceptions without blind retries.

- **Reliable CUDA OOM Identification**:
  - Instead of brittle substring matching on `RuntimeError`, OOM identification must inspect PyTorch CUDA exception attributes or specific error codes appropriate to the installed PyTorch version (e.g. checking `torch.cuda.OutOfMemoryError` where available or validating exact CUDA driver error codes).
- **Recovery Limits & Safety**:
  - `torch.cuda.empty_cache()` does not guarantee recovery from severe OOM states.
  - Define bounded recovery: a single controlled cleanup cycle (`_purge_gpu_references()` + cache clearing) followed by immediate failure escalation if model/CUDA state remains unstable.
  - **Do not blindly retry** every GPU error.
- **Error Differentiation**:
  - Distinguish genuine CUDA OOM exceptions from unrelated runtime failures (e.g., model corruption, tensor dimension mismatches). Unrelated errors bypass OOM recovery and raise immediately.

---

## 6. Security & Audit Logging
**Objective**: Ensure strict data privacy and compliance.

- **Prohibited Logging**:
  - **Strictly prohibit** logging raw audio, reference audio bytes, sensitive input text, user credentials, and encryption keys.
  - Limit logs to minimum necessary operational metadata (timestamp, request ID, error code, execution duration).
- **Security Claims Verification**:
  - AES-256-GCM encryption, key management schemes, and profile isolation are classified as **unverified** unless backed by explicit implementation and test evidence in the repository.

---

## 7. Testing Strategy & Separation
**Objective**: Maintain clear boundaries between test execution tiers and historical reports.

- **Test Execution Tiers**:
  1. **Mocked Unit Tests**: Isolated logic validation (parameter validation, mock OOM recovery, schema checks). **Mocked GPU tests do not constitute evidence of physical GPU behavior.**
  2. **API Contract Tests**: Endpoint validation against the error taxonomy and JSON schemas.
  3. **Real-Model Integration Tests**: Verification using physical hardware weights. Must explicitly verify actual WAV structure: exactly 24 kHz, mono, PCM-16.
  4. **Hardware-Dependent Concurrency Tests**: VRAM, latency, and load tests executed on dedicated GPU clusters.
- **Regression Execution Status**:
  - Preserve individual historical test counts: Phase 1 (5), Phase 2 (3), Phase 3 (7), and Phase 4 (23).
  - Combined Phase 1–4 regression suite execution status is **Planned / Pending execution** (no combined execution report currently exists).
- **Specialized Test Scenarios**:
  - **Consent-Revocation Race Condition**: A test scenario where a synthesis request begins authorization and consent is revoked *while the request is in progress*. The implementation defines and tests whether in-flight inference completes or terminates, while strictly ensuring **no subsequent requests** are permitted and no unauthorized audio is leaked once revocation takes effect.
  - **Deletion-Failure State**: Verifying that if reference audio deletion fails, the profile remains locked and unauthorized.

---

## 8. Acceptance Criteria & Status Summary

| Category | Criteria | Status |
| :--- | :--- | :--- |
| **API Contract** | 100% compliance with error taxonomy and AudioContract output format. | Planned |
| **Consent & Revocation** | Zero leakage for revoked profiles; race-condition handling; deletion failures retain locks. | Planned |
| **Resource Management** | Device-wide VRAM policy (≤ 5.5 GB) enforced; no unverified auto-scaling. | Planned |
| **Security & Logging** | Zero sensitive data (audio/text/keys) logged. | Verified (Constraints) / Planned (Enforcement) |
| **Regression Suite** | Combined Phase 1–4 regression execution across all historical test suites. | Planned / Pending Execution |

*Note: Production readiness is explicitly **not claimed**.*

---

## Phase Breakdown & Dependencies
1. **API Gateway Contract & Error Taxonomy Alignment** (2 days)
2. **Consent, Revocation & Race-Condition Test Suite** (3 days)
3. **Hardware Latency & Decoupled Profiling** (4 days)
4. **Controlled Concurrency & VRAM Stress Benchmarking** (5 days)
5. **Regression Suite Execution & Security Audit** (3 days)

## Risks & Mitigations
- **Risk**: GPU OOM cascades under concurrent traffic → **Mitigation**: Conservative worker limits and strict queue backpressure.
- **Risk**: Stale authorization cache → **Mitigation**: Synchronous lookup or event-driven invalidation; no 5-min TTL reliance.
- **Risk**: Deletion failure leaving profile accessible → **Mitigation**: Enforce persistent revocation lock on deletion failure.

## Verified vs. Planned vs. Unverified
- **Verified**: OmniVoice integration, parameter filtering (`speed`/`emotion`), audio contract normalization (24kHz mono PCM_16), individual test suites (Phase 1: 5, Phase 2: 3, Phase 3: 7, Phase 4: 23).
- **Planned**: API Gateway integration, automated revocation webhook, concurrency throttling, combined regression execution.
- **Provisional**: Timeouts (60s/30s), worker pool concurrency counts.
- **Unverified Assumptions**: Per-task GPU memory attribution, unverified encryption implementations, physical GPU behavior under high concurrency, exact production consent-resolution method signature (pending source verification).

---
*Date: 2026-12-01*
*Co-Authored-By: Claude Opus 4.5 <noreply@anthropic.com>*
*🤖 Generated with [Claude Code](https://claude.com/claude-code)*
