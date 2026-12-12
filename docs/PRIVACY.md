# VOXORA Privacy & Data Handling (`T9.3`)

## What Data Is Stored
Per profile inside `storage/profiles/<profile_id>/`:
- `audio.enc` — Reference WAV encrypted at rest with **AES-256-GCM** (`VOXORA_MASTER_KEY`, 12-byte random nonce, `profile_id` AAD, SHA-256 verified on decryption).
- `embedding.enc` — Speaker vector encrypted with **AES-256-GCM**.
- `consent.json` — Explicit subject type (`self` or `third_party`), `statement_version`, authorized `scope` list, grant timestamp, and revocation timestamp.
- `meta.json` — Profile metadata (`profile_id`, display name, sample rate, duration, QC summary, consent status, `pending_deletion` flag).
- `storage/profiles/audit.jsonl` — Append-only lifecycle audit log (`event`, `profile_id`, `utc_time`, `outcome`). Never logs raw audio bytes, user transcripts, or encryption keys.

## User Rights & Controls Verified in Code
1. **Explicit Consent & Scope (`B1`, `T3.3`):** Profiles without `granted=True`, `statement_version`, `subject_type`, and non-empty `scope` are rejected. Synthesis checks `consent["scope"]` against the call context (`tts_synthesis` / `voice_agent`).
2. **Revocation & Deletion (`POST /profiles/{id}/revoke`, `DELETE /profiles/{id}`):** Marks consent revoked first, clears cached prompts from GPU memory, deletes `audio.enc` and `embedding.enc`, retries failed deletions on startup (`retry_pending_deletions()`), and returns a SHA-256 `deletion_receipt`. Blocked synthesis attempts return HTTP `403`.
3. **Data Portability (`GET /profiles/{id}/export`):** Exports metadata, consent record, and profile audit trail with a SHA-256 integrity hash.
4. **Path & Symlink Isolation (`storage.py`):** Rejects symlinks and non-conforming profile IDs (`^[A-Za-z0-9_-]{16,64}$`), asserting resolved paths remain strictly inside `storage/profiles/`.
5. **Third-Party Spoken Consent Enforcement (`WS11`, `fe9afa9`):** Server-generated anti-replay challenges (`/profiles/consent-challenge`, `/profiles/verify-consent`) bind each single-use challenge with expiry to the authenticated owner and target `profile_id`. `third_party` profiles remain blocked until `spoken_consent_verified is True` across HTTP routes, SDK calls, and direct `OmniVoiceAdapter` synthesis calls (`POST /synthesize/zero-shot` rejects `third_party` outright).
6. **Windows Desktop Key Isolation (`src/desktop/security.py`):** Per-user `VOXORA_MASTER_KEY` tokens are protected via Windows DPAPI (`CryptProtectData` / `CryptUnprotectData`), corrupted `master_key.dpapi` files fail closed without overwriting existing encrypted profiles, and production DPAPI raises errors on non-Windows hosts (reversible DPAPI mocks exist solely inside non-Windows unit tests).
