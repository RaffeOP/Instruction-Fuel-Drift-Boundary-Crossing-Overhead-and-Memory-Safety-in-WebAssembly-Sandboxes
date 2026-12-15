#!/usr/bin/env python3
"""Generates nested pointer-chase kernels at 16 MiB and 64 MiB working sets.

These supplement the 39-kernel adversarial search to measure the actual worst-case
cost per fuel unit under realistic 16 MiB and 64 MiB instance memory caps.
"""

import csv
from pathlib import Path

from adversarial_kernels import CACHE_LINE, OUT_DIR, chase, size_label

ROOT = Path(__file__).resolve().parent.parent
MEMCAP_PLAN = ROOT / "data" / "adversarial_memcap_plan.csv"

CONFIGS = [
    (1 << 24, 1, 20),
    (1 << 24, 4, 20),
    (1 << 24, 16, 20),
    (1 << 24, 64, 20),
    (1 << 26, 1, 3),
    (1 << 26, 4, 3),
    (1 << 26, 16, 3),
    (1 << 26, 64, 3),
]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    for ws, unroll, reps in CONFIGS:
        suffix = "" if unroll == 1 else f"_u{unroll}"
        name = f"adv_chase_s{CACHE_LINE}_{size_label(ws)}{suffix}"
        path = OUT_DIR / f"{name}.wat"
        if not path.exists():
            path.write_text(chase(ws, CACHE_LINE, unroll))
        rows.append({
            "kernel": name,
            "group": "adv_chase",
            "opt_level": "wat",
            "path": str(path),
            "reps": reps,
        })
    with MEMCAP_PLAN.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["kernel", "group", "opt_level", "path", "reps"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {len(rows)} rows to {MEMCAP_PLAN}")


if __name__ == "__main__":
    main()
