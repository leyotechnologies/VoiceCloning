# Archived Historical Artifacts (`docs/archive/`)

> **WARNING — ARCHIVED / FROZEN SNAPSHOT ONLY:** Files in this directory are historical snapshots preserved solely for provenance and are **no longer maintained**. Do not use them as an active project tracker.

## Canonical Active Tracker
Use [**`docs/VOXORA_Project_Tracker.csv`**](../VOXORA_Project_Tracker.csv) (101 reconciled tasks across Stages `0–1C` and `WS1–WS13`) as the single source of truth for current task status, ownership, commit evidence, and release blockers.

## Archived Files
| File | Snapshot Date / Baseline | Status | Reason Archived |
| :--- | :--- | :--- | :--- |
| [`VOXORA_Project_Tracker_legacy_2026-12-02.xlsx`](VOXORA_Project_Tracker_legacy_2026-12-02.xlsx) *(formerly `docs/VOXORA_Project_Tracker.xlsx`)* | `2026-12-02` (`stage-1c-verified`, last updated `2026-12-07` in `38c0e32`) | **ARCHIVED / SUPERSEDED** | Legacy 74-row / 9-column workbook predating `WS10–WS13`; `openpyxl`/`xlsxwriter` are absent from `.venv`, so OOXML styles and 4-tab `Overview` formulas cannot be safely synchronized in-place without risk of corruption. |
