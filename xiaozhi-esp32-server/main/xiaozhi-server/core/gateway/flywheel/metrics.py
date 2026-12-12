"""Daily metrics aggregation and before/after comparison for flywheel visualization."""
from collections import defaultdict
from datetime import datetime, timedelta

from core.gateway import conversations


def _percentile(sorted_vals: list[float], pct: float) -> int | None:
    if not sorted_vals:
        return None
    idx = min(len(sorted_vals) - 1, max(0, int(round((len(sorted_vals) - 1) * pct))))
    return round(sorted_vals[idx])


def _is_anomaly(item: dict) -> bool:
    if item.get("auto_tags"):
        return True
    fb = (item.get("feedback") or {}).get("rating")
    return fb == "down"


def _is_fast_hit(item: dict) -> bool:
    tel = item.get("telemetry") or {}
    if tel.get("route") == "L1_FAST" or tel.get("cache_hit") is True:
        return True
    return item.get("layer") in ("skill", "call")


def _item_latency(item: dict) -> float | None:
    if item.get("first_audio_ms") is not None:
        return float(item["first_audio_ms"])
    if item.get("total_ms") is not None:
        return float(item["total_ms"])
    return None


def compute_metrics(agent: str = "all", days: int = 14, granularity: str = "turn") -> dict:
    """Compute latency, anomaly rate, and fast-hit rate series by `turn`, `hour`, or `day`."""
    days = max(1, min(int(days or 14), 90))
    granularity = granularity if granularity in ("turn", "hour", "day") else "turn"
    res = conversations.query(agent=agent, limit=500, offset=0)
    items = [x for x in res["items"] if x.get("layer") not in ("wake", "filter")]
    # items from query() are newest-first; reverse to chronological order
    chrono = list(reversed(items))

    series = []
    if granularity == "turn":
        recent = chrono[-30:]
        for idx, item in enumerate(recent):
            win = recent[max(0, idx - 4):idx + 1]
            w_anom = sum(1 for x in win if _is_anomaly(x))
            w_fast = sum(1 for x in win if _is_fast_hit(x))
            lat = _item_latency(item)
            ts = float(item.get("ts") or 0)
            label = f"#{idx + 1} " + (datetime.fromtimestamp(ts).strftime("%H:%M") if ts else "")
            series.append({
                "label": label.strip(),
                "date": label.strip(),
                "count": 1,
                "p50_ms": round(lat) if lat is not None else None,
                "p90_ms": round(lat) if lat is not None else None,
                "error_rate": round(100.0 * w_anom / len(win), 1),
                "fast_hit_rate": round(100.0 * w_fast / len(win), 1),
            })
    else:
        span_sec = 86400 if granularity == "hour" else days * 86400
        cutoff = datetime.now().timestamp() - span_sec
        fmt = "%m-%d %H:00" if granularity == "hour" else "%Y-%m-%d"
        buckets: dict[str, list[dict]] = defaultdict(list)
        for item in chrono:
            ts = float(item.get("ts") or 0)
            if ts < cutoff:
                continue
            buckets[datetime.fromtimestamp(ts).strftime(fmt)].append(item)
        for key in sorted(buckets):
            b_items = buckets[key]
            lats = sorted(lat for x in b_items if (lat := _item_latency(x)) is not None)
            cnt = len(b_items)
            anoms = sum(1 for x in b_items if _is_anomaly(x))
            fasts = sum(1 for x in b_items if _is_fast_hit(x))
            series.append({
                "label": key[5:] if granularity == "day" else key,
                "date": key,
                "count": cnt,
                "p50_ms": _percentile(lats, 0.5),
                "p90_ms": _percentile(lats, 0.9),
                "error_rate": round(100.0 * anoms / cnt, 1) if cnt else 0.0,
                "fast_hit_rate": round(100.0 * fasts / cnt, 1) if cnt else 0.0,
            })

    all_lat = sorted(lat for x in items if (lat := _item_latency(x)) is not None)
    total_count = len(items)
    total_anom = sum(1 for x in items if _is_anomaly(x))
    total_fast = sum(1 for x in items if _is_fast_hit(x))

    return {
        "agent": agent or "all",
        "days": days,
        "granularity": granularity,
        "summary": {
            "count": total_count,
            "p50_ms": _percentile(all_lat, 0.5),
            "p90_ms": _percentile(all_lat, 0.9),
            "error_rate": round(100.0 * total_anom / total_count, 1) if total_count else 0.0,
            "fast_hit_rate": round(100.0 * total_fast / total_count, 1) if total_count else 0.0,
        },
        "series": series,
    }


def compare_window(applied_ts: float, agent: str = "all", window_days: int = 7) -> dict:
    """Compare anomaly rate and P50 latency before vs after an optimization was applied."""
    res = conversations.query(agent=agent, limit=500, offset=0)
    items = [x for x in res["items"] if x.get("layer") not in ("wake", "filter")]
    span = window_days * 86400
    before = [x for x in items if applied_ts - span <= float(x.get("ts") or 0) < applied_ts]
    after = [x for x in items if applied_ts <= float(x.get("ts") or 0) <= applied_ts + span]

    def _stats(rows: list[dict]):
        if not rows:
            return 0, None, None
        anom = sum(1 for x in rows if _is_anomaly(x))
        lats = sorted(
            float(x["first_audio_ms"] if x.get("first_audio_ms") is not None else x["total_ms"])
            for x in rows
            if x.get("first_audio_ms") is not None or x.get("total_ms") is not None
        )
        return len(rows), round(100.0 * anom / len(rows), 1), _percentile(lats, 0.5)

    bc, b_err, b_p50 = _stats(before)
    ac, a_err, a_p50 = _stats(after)
    return {
        "before_count": bc,
        "before_error_rate": b_err,
        "before_p50_ms": b_p50,
        "after_count": ac,
        "after_error_rate": a_err,
        "after_p50_ms": a_p50,
    }
