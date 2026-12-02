# Profile Storage Audit (`PROFILE_STORAGE_AUDIT.md`)

**Audit Date:** 2026-12-02  
**Scope:** Read-only inspection of `VoiceProfileManager` (`src/engine/profile/manager.py`), `SecureStorage` (`src/engine/profile/storage.py`), and downstream callers (`src/api/app.py`, `src/engine/provider/omnivoice.py`), compared against design and phase documentation (`docs/steps/STEP_14_CORE_ENGINE_DESIGN.md`, `docs/steps/STEP_15_IMPLEMENTATION_PLAN.md`, `docs/steps/STEP_16_PHASE_3_REPORT.md`).

---

## 1. What `VoiceProfileManager` Actually Stores

Inspected `src/engine/profile/manager.py` and `src/engine/profile/storage.py`:

1. **Metadata (`storage/profiles/profiles.json`)**
   - `register_profile(profile_id=None, consent=True, metadata=None)` writes a JSON entry keyed by `profile_id` containing:
     - `profile_id`: provided ID or `secrets.token_urlsafe(16)`
     - `consent_status`: `"active"` or `"revoked"`
     - `reference_audio_hash`: SHA-256 hex digest computed by `self._hash_reference_audio()` **with no arguments**, which hashes the hardcoded literal `b"placeholder_reference_audio"` (`manager.py:70, 201-213`).
     - `created_at`: UTC ISO timestamp
     - Any arbitrary keys passed in `metadata`.
   - On disk currently (`storage/profiles/profiles.json`), the file contains `{}` (2 bytes).

2. **`storage/profiles/{profile_id}/audio.wav` (NOT real audio, NOT encrypted)**
   - `register_profile()` does **not** accept audio bytes or an audio file path.
   - Lines 89–91 of `manager.py` write `reference_audio_hash.encode('utf-8')` (the 64-byte UTF-8 hex string of the placeholder SHA-256 hash) directly to `storage/profiles/{profile_id}/audio.wav` using `audio_path.write_bytes(...)`.
   - `SecureStorage.store_reference_audio()` and `SecureStorage.retrieve_reference_audio()` are never called by `VoiceProfileManager`.

3. **Speaker Embeddings**
   - **None.** Neither `VoiceProfileManager` nor `SecureStorage` extracts, stores, reads, or deletes speaker embeddings.

4. **Encryption & Access Permissions**
   - **None.** Neither `manager.py` nor `storage.py` imports `cryptography` or performs AES-256-GCM (or any other) encryption.
   - `SecureStorage` (`storage.py`) writes/reads plaintext bytes via `Path.write_bytes()` / `Path.read_bytes()` and sets no restricted OS/filesystem ACLs or permissions. (Note: `storage.py` also defines `class SecureStorage` twice—lines 10–19 and 28–98—where the second definition shadows the first.)

---

## 2. Contradictions Between Documentation and Implementation

| Topic | Claimed in Docs | Actual Code Behavior |
| :--- | :--- | :--- |
| **Reference audio storage** | `STEP_15` (§2.4): reference audio securely stored in restricted profile directories; `STEP_16_PHASE_3_REPORT` (§3): stored in encrypted `storage/profiles/{voice_profile_id}/audio.wav` (AES-256-GCM, key managed externally). | `register_profile()` does not accept audio; writes the 64-byte ASCII hex hash of `b"placeholder_reference_audio"` unencrypted into `audio.wav`. |
| **Reference audio hash** | `STEP_15` (§2.4): immutable SHA-256 hash of enrollment audio; `STEP_14` (§5.1): placeholder hash only for schema demonstration, must use actual enrollment audio. | `register_profile()` always calls `_hash_reference_audio()` with `audio_bytes=None`, hashing `b"placeholder_reference_audio"`. |
| **Speaker embeddings** | `STEP_15` (§2.4) & `STEP_16_PHASE_3_REPORT` (§3): `revoke_consent()` deletes derived speaker embeddings. | No embeddings are ever created or stored. |
| **Encryption & ACLs** | `STEP_16_PHASE_3_REPORT` (§3): AES-256-GCM encryption + restricted permissions. | Zero encryption code; plain `write_bytes` / `read_bytes`; no permission hardening. |
| **Revocation exception handling** | `manager.py:116` docstring & code: raises `ConsentRevokedError` when `consent_status == "revoked"`. | `ConsentRevokedError` is **not imported** in `src/engine/profile/manager.py`, causing `NameError` at runtime when `get_profile()` hits a revoked profile (and `ImportError` when importing `test_phase_3.py`). |
| **End-to-end `/synthesize` wiring** | `app.py:24` passes `voice_profile = voice_profile_manager.get_profile(body.voice_profile_id)` to `SynthesizeRequest`. | `get_profile()` returns only metadata from `profiles.json` (no `reference_audio` or `reference_audio_path`), while `OmniVoiceAdapter._run_inference()` (`omnivoice.py:79-84`) raises `InvalidInputError("Reference audio not provided in voice profile")` unless one of those keys is present. |
