"""Read-only, local transcript diagnostics. No heuristics change saved content."""

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from typing import Any
from zlib import crc32

from .archive import Episode, archive_path, verified_body
from .preflight import digest
from .progress import CourseSnapshot


def saved_events(directory: Path) -> dict[str, dict[str, int]]:
    path = directory / ".baidu-timing.jsonl"
    recent: dict[str, dict[str, int]] = {}
    if path.is_symlink() or not path.is_file():
        return recent
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (
                isinstance(row, dict)
                and row.get("status") == "saved"
                and isinstance(row.get("fsid"), str)
            ):
                recent[row["fsid"]] = {k: v for k, v in row.items() if type(v) is int and v >= 0}
    return recent


def audit(directory: Path, episodes: list[Episode]) -> dict[str, Any]:
    snapshot = CourseSnapshot(directory)
    snapshot.inspect(episodes)
    events = saved_events(directory)
    rates: dict[str, float] = {}
    flags: dict[str, list[str]] = defaultdict(list)
    exact: dict[str, str] = {}
    # Sample uncommon character shingles. Keep only compact hashes in memory.
    index: dict[int, list[str]] = defaultdict(list)
    sizes: dict[str, int] = {}
    chars = 0
    steps = []
    elapsed: list[int] = []
    stamps: list[int] = []
    calls = blanks = relocations = 0
    for ep, state in snapshot.statuses:
        if state != "saved":
            continue
        key = ep.fsid
        path = archive_path(directory, ep)
        body = verified_body(ep, path.read_text(encoding="utf-8"))
        text = "".join(body.split())
        chars += len(body)
        if not text or text.endswith(("...", "…")) or text[-1] not in "。！？.!?”」』）)":
            flags[key].append("末句需核对")
        if len(text) < 80:
            flags[key].append("短稿")
        paragraphs = [p for p in re.split(r"[。！？\n]", text) if len(p) >= 40]
        repeats = sum((n - 1) * len(p) for p, n in Counter(paragraphs).items())
        if repeats >= max(100, len(text) * 0.15):
            flags[key].append("长句重复")
        event = events.get(key, {})
        if event.get("characters") == len(body):
            duration = event.get("duration_s", 0)
            if 60 <= duration <= 86400:
                rates[key] = len(text) * 60 / duration
            if "steps" in event:
                steps.append(event["steps"])
                calls += event.get("calls", 0)
                blanks += event.get("blanks", 0)
                relocations += event.get("relocations", 0)
            if "elapsed_ms" in event:
                elapsed.append(event["elapsed_ms"])
                if "timestamp_ms" in event:
                    stamps.append(event["timestamp_ms"])
        fingerprint = digest(text)
        if fingerprint in exact:
            flags[key].append("重复正文 " + exact[fingerprint])
            continue
        exact[fingerprint] = key
        if len(text) < 200:
            continue
        # Stable sample membership across restarts. Hash collisions only add review candidates.
        shingles = (crc32(text[i : i + 12].encode()) for i in range(len(text) - 11))
        sample = {h for h in shingles if h % 16 == 0}
        if len(sample) < 10:
            continue
        counts: Counter[str] = Counter()
        for h in sample:
            bucket = index[h]
            if len(bucket) < 32:
                counts.update(bucket)
                bucket.append(key)
        sizes[key] = len(sample)
        for other, overlap in counts.most_common(3):
            if overlap >= 0.8 * min(sizes[other], sizes[key]):
                flags[key].append("疑似近似或包含另一集 " + other)
                break
    typical = median(rates.values()) if len(rates) >= 5 else None
    if typical:
        for key, rate in rates.items():
            if rate < typical * 0.4:
                flags[key].append("每分钟字符少于本课中位数的40%")
    return {
        "saved": snapshot.saved,
        "characters": chars,
        "missing": len(snapshot.pending) + len(snapshot.deferred),
        "conflicts_or_legacy": snapshot.review,
        "duration_samples": len(rates),
        "median_chars_per_minute": round(typical, 1) if typical else None,
        "timed_episodes": len(steps),
        "steps": sum(steps),
        "timing": {
            "samples": len(elapsed),
            "median_before_submit_ms": median(elapsed) if elapsed else None,
            "longest_before_submit_ms": max(elapsed, default=None),
            "first_to_last_save_ms": max(stamps) - min(stamps) if len(stamps) >= 2 else None,
            "native_calls": calls,
            "blank_or_stale": blanks,
            "relocations": relocations,
        },
        "flagged": [
            {
                "fsid": e.fsid,
                "title": e.title,
                "checks": flags[e.fsid],
                "chars_per_minute": round(rates[e.fsid], 1) if e.fsid in rates else None,
            }
            for e in episodes
            if e.fsid in flags
        ],
    }
