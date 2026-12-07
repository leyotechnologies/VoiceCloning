"""Human listening test CSV analyzer: mean, std, 95% CI, inter-rater agreement, PNG bar chart (T7.3)."""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
from PIL import Image, ImageDraw


def _summary_stats(values: List[float]) -> Dict[str, Any]:
    if not values:
        return {"n": 0, "mean": None, "std": None, "ci95": None}
    arr = np.asarray(values, dtype=np.float64)
    n = int(arr.size)
    mean = float(np.mean(arr))
    std = float(np.std(arr, ddof=1)) if n > 1 else 0.0
    ci95 = float(1.96 * (std / math.sqrt(n))) if n > 1 else 0.0
    return {
        "n": n,
        "mean": round(mean, 3),
        "std": round(std, 3),
        "ci95": round(ci95, 3),
        "ci_low": round(mean - ci95, 3),
        "ci_high": round(mean + ci95, 3),
    }


def analyze_listening_csv(csv_path: Path, chart_out: Path | None = None) -> Dict[str, Any]:
    """Compute per-sample & overall MOS/SMOS stats, agreement, A/B win rates, and optional chart."""
    with open(csv_path, encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))

    mos_all: List[float] = []
    smos_all: List[float] = []
    by_sample: Dict[str, Dict[str, List[float]]] = defaultdict(lambda: {"mos": [], "smos": []})
    ab_counts: Dict[str, int] = defaultdict(int)
    listeners = set()
    native_count = 0

    for row in rows:
        listeners.add(row.get("listener_id", ""))
        if str(row.get("native_tamil", "")).lower() in ("true", "1", "yes"):
            native_count += 1
        mos = float(row["mos"])
        smos = float(row["smos"])
        sid = row.get("sample_id", "unknown")
        mos_all.append(mos)
        smos_all.append(smos)
        by_sample[sid]["mos"].append(mos)
        by_sample[sid]["smos"].append(smos)
        ab = (row.get("ab_preference") or "").strip().upper()
        if ab:
            ab_counts[ab] += 1

    # Inter-rater agreement metric: mean within-sample SD & % within +/-1 of sample mean
    within_sds = []
    within_one_hits = 0
    total_pairs = 0
    for sid, vals in by_sample.items():
        if len(vals["mos"]) > 1:
            within_sds.append(float(np.std(vals["mos"], ddof=1)))
        mean_m = float(np.mean(vals["mos"]))
        for v in vals["mos"]:
            total_pairs += 1
            if abs(v - mean_m) <= 1.0:
                within_one_hits += 1

    per_sample_summary = {
        sid: {"mos": _summary_stats(vals["mos"]), "smos": _summary_stats(vals["smos"])}
        for sid, vals in sorted(by_sample.items())
    }
    report = {
        "total_ratings": len(rows),
        "unique_listeners": len([x for x in listeners if x]),
        "native_tamil_ratings": native_count,
        "overall_mos": _summary_stats(mos_all),
        "overall_smos": _summary_stats(smos_all),
        "ab_preferences": dict(ab_counts),
        "inter_rater_agreement": {
            "mean_within_sample_mos_sd": round(float(np.mean(within_sds)), 3) if within_sds else 0.0,
            "pct_within_1pt_of_mean": round(within_one_hits / max(total_pairs, 1), 3),
        },
        "per_sample": per_sample_summary,
    }

    if chart_out is not None and rows:
        _render_bar_chart(report, chart_out)
        report["chart_path"] = str(chart_out)

    return report


def _render_bar_chart(report: Dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (640, 320), (15, 23, 42))
    draw = ImageDraw.Draw(img)
    mos_mean = report["overall_mos"]["mean"] or 0.0
    smos_mean = report["overall_smos"]["mean"] or 0.0
    bars = [("Overall MOS", mos_mean, (56, 189, 248)), ("Overall SMOS", smos_mean, (34, 197, 94))]
    for idx, (label, val, color) in enumerate(bars):
        x0 = 120 + idx * 240
        h = int((val / 5.0) * 180)
        draw.rectangle([x0, 240 - h, x0 + 110, 240], fill=color)
        draw.text((x0 + 10, 250), f"{label}: {val:.2f}/5", fill=(226, 232, 240))
    draw.text((24, 20), f"VOXORA Listening Results (n={report['total_ratings']} ratings)", fill=(248, 250, 252))
    img.save(out_path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Analyze VOXORA listening evaluation CSV.")
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("--chart", type=Path, default=None)
    args = parser.parse_args()
    print(json.dumps(analyze_listening_csv(args.csv_path, chart_out=args.chart), indent=2))
