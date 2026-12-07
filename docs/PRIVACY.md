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
5. **Known Pending Gap:** Server-side third-party spoken consent verification (`T3.2`) is flagged as future work; `third_party` currently stores a metadata flag only.
