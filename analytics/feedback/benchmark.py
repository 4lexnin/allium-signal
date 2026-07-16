#!/usr/bin/env python3
"""
Benchmark engine — the loop's JUDGMENT.

Turns raw per-asset metrics + snapshot history into:
  - velocity (metric per day of age) — an immediate signal, works from day one
  - window values at 7/14/28/60/90 days of age — reconstructed from snapshot history
  - a decay classification (Jay's test): tracking / ramping / proven / plateaued / decayed

Honest about sparse data: window values + decay classification only activate once
enough dated snapshots have accumulated. Until then an asset is "tracking" and we
rank by velocity + current total. The classification sharpens automatically as the
daily cron records more snapshots.
"""

from datetime import datetime, timezone, timedelta

import config
import snapshots

# which cumulative metric defines "performance" per channel
METRIC_KEY = {"x": "engagement", "linkedin": "engagement", "blog": "pageviews"}
# which snapshot source backs each channel
SOURCE_FOR = {"x": "x", "linkedin": "linkedin", "blog": "ga4"}


def _parse(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _window_points(source: str, asset_id: str, published_at: str, metric: str) -> list:
    """For each benchmark window N, the cumulative metric at the first snapshot
    taken when the asset was >= N days old. Returns [(window, value, date), ...]."""
    hist = snapshots.history(source)
    pub = _parse(published_at)
    if not hist or not pub:
        return []
    pts = []
    for w in config.BENCHMARK_WINDOWS:
        target = pub + timedelta(days=w)
        for snap in hist:  # oldest first
            sd = _parse(snap["date"])
            if sd and sd >= target and asset_id in snap.get("metrics", {}):
                val = snap["metrics"][asset_id].get(metric)
                if val is not None:
                    pts.append((w, val, snap["date"]))
                break
    return pts


def _classify(points: list, age: int) -> str:
    """Decay verdict from the reconstructed curve. A real curve requires >= 2
    points from DIFFERENT snapshot dates — otherwise every window collapses to the
    same day's cumulative value and looks (falsely) flat. Until then: 'tracking'."""
    if age < 7 or len(points) < 2:
        return "tracking"
    if len({d for _, _, d in points}) < 2:      # only one real observation date
        return "tracking"
    by_date = sorted(points, key=lambda p: p[2])
    earlier, later = by_date[0][1], by_date[-1][1]
    reached_90 = any(w == 90 for w, _, _ in points)
    if earlier <= 0:
        return "ramping" if later > 0 else "plateaued"
    growth = (later - earlier) / earlier
    if growth > 0.15:
        return "proven" if reached_90 else "ramping"
    if growth < 0.02:
        return "decayed" if reached_90 else "plateaued"
    return "proven" if reached_90 else "ramping"


def analyze(assets: list[dict], metrics_by_source: dict[str, dict]) -> dict:
    """Enrich each asset with metrics/velocity/windows/status and roll up per channel.

    metrics_by_source: {"x": {asset_id: {metric: val}}, ...} — the latest snapshot
    for each channel (as returned by the outcome adapters)."""
    enriched = []
    for a in assets:
        ch = a["type"]
        source = SOURCE_FOR.get(ch, ch)
        metric = METRIC_KEY.get(ch, "engagement")
        latest = metrics_by_source.get(source, {}).get(a["asset_id"])
        age = a.get("age_days") or 0

        perf = None
        velocity = None
        if latest is not None:
            perf = latest.get(metric)
            if perf is not None:
                velocity = round(perf / max(age, 1), 2)

        points = _window_points(source, a["asset_id"], a.get("published_at", ""), metric)
        status = _classify(points, age) if perf is not None else "no-data"

        enriched.append({
            **a,
            "metrics": latest,
            "perf": perf,
            "velocity": velocity,
            "windows": {w: v for w, v, _ in points},
            "status": status,
        })

    # ── per-channel rollups ──────────────────────────────────────────────────
    channels = {}
    for ch in ("x", "linkedin", "blog"):
        metric = METRIC_KEY[ch]
        vals = [e["perf"] for e in enriched if e["type"] == ch and e["perf"] is not None]
        items = [e for e in enriched if e["type"] == ch]
        agg = {
            "count": len(items),
            "metric": metric,
            "measured": len(vals),
            "total": sum(vals) if vals else None,
            "avg": round(sum(vals) / len(vals), 1) if vals else None,
            "median": round(sorted(vals)[len(vals) // 2], 1) if vals else None,
            "max": max(vals) if vals else None,
        }
        channels[ch] = agg

    return {"assets": enriched, "channels": channels}


if __name__ == "__main__":
    import inventory
    assets = inventory.collect()
    # Read from stored snapshots (loop memory) — never pull live here.
    x_metrics = (snapshots.latest("x") or {}).get("metrics", {})
    result = analyze(assets, {"x": x_metrics})
    ch = result["channels"]
    print("Channel rollups:")
    for name, agg in ch.items():
        print(f"  {name:>9}: {agg['count']} assets, {agg['measured']} measured, "
              f"total {agg['metric']}={agg['total']}, avg={agg['avg']}, max={agg['max']}")
    ranked = sorted([e for e in result["assets"] if e["velocity"] is not None],
                    key=lambda e: e["velocity"], reverse=True)
    print("\nTop by velocity (engagement/day):")
    for e in ranked[:6]:
        print(f"  {e['velocity']:>7}/d  age {e['age_days']:>3}d  [{e['status']}]  {e['title'][:52]}")
    dist = {}
    for e in result["assets"]:
        dist[e["status"]] = dist.get(e["status"], 0) + 1
    print(f"\nStatus distribution: {dist}")
