#!/usr/bin/env python3
"""
Snapshot store — the loop's MEMORY.

Social/search APIs return CURRENT cumulative metrics, not history. To reconstruct
Jay's decay curve (how an asset performs at 7/14/28/60/90 days of age) we record a
dated snapshot of every asset's metrics on each daily run, and the benchmark engine
reads that accumulated history.

Layout:  analytics/feedback/cache/snapshots/<source>/<YYYY-MM-DD>.json
Each file: {"date": "YYYY-MM-DD", "metrics": {asset_id: {metric: value, ...}}}
"""

import json
from datetime import datetime, timezone

import config

_ROOT = config.CACHE_DIR / "snapshots"


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def save(source: str, metrics: dict, date_str: str | None = None) -> str:
    d = date_str or _today()
    out_dir = _ROOT / source
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{d}.json"
    path.write_text(json.dumps({"date": d, "metrics": metrics}, indent=2))
    return str(path)


def history(source: str) -> list[dict]:
    """All snapshots for a source, oldest first: [{date, metrics}, ...]."""
    src_dir = _ROOT / source
    if not src_dir.exists():
        return []
    snaps = []
    for f in sorted(src_dir.glob("*.json")):
        try:
            snaps.append(json.loads(f.read_text()))
        except Exception:
            continue
    return snaps


def latest(source: str) -> dict | None:
    hist = history(source)
    return hist[-1] if hist else None
