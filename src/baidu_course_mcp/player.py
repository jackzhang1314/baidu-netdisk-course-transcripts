"""One bounded window of player work, reconciled with disk after every submission."""

import json
import os
import re
import secrets
import time
from hashlib import sha256
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .archive import Episode, archive_path, save_transcript, verified_body
from .checkpoint import Attempt, journal, observe, read_attempts
from .preflight import Hint, digest
from .progress import CourseSnapshot, refresh_progress


@dataclass
class Window:
    episodes: list[Episode]
    hints: dict[str, Hint]


class PlayerQueue:
    def __init__(self, root: Path, snapshot: CourseSnapshot, episodes: list[Episode]) -> None:
        self.root = root
        self.snapshot = snapshot
        self.directory = snapshot.directory
        self.episodes = episodes
        self.window = Window([], {})
        self.seq = secrets.token_hex(12)
        self.last: dict[str, Any] = {}
        self._last_payload = ""
        self._hashes: dict[Episode, tuple[tuple[int, ...], str]] = {}

    def prepare(self, episodes: list[Episode], hints: dict[str, Hint]) -> None:
        self.window = Window(episodes, hints)
        self.seq = secrets.token_hex(12)
        self.last = {}
        with journal(self.directory) as items:
            for e in episodes:
                hint = hints.get(e.fsid)
                if hint and hint.mismatch:
                    observe(items.setdefault(e.fsid, Attempt()), "changed", time.time())
        self.snapshot.inspect(self.episodes)

    def plan(self) -> dict[str, Any]:
        snapshot = self.snapshot
        items = read_attempts(self.directory)
        eligible = set(snapshot.pending)
        current = next((e for e in self.window.episodes if e in eligible), None)
        result: dict[str, Any] = {
            "seq": self.seq,
            "saved": snapshot.saved,
            "total": len(self.episodes),
            "deferred": len(snapshot.deferred),
            "review": snapshot.review,
            "missing": len(eligible) + len(snapshot.deferred),
            "remaining": len(eligible),
            "next": None,
            "action": "refill" if eligible else "stop",
        }
        if current:
            key = current.fsid
            attempt = items.get(key, Attempt())
            hint = self.window.hints.get(key)
            position = self.episodes.index(current)
            previous = self.episodes[max(0, position - 10) : position]
            result.update(
                previous=[e.title for e in previous],
                next={
                    "fsid": key,
                    "title": current.title,
                    "filename": hint.filename if hint else None,
                },
                action=attempt.action,
                reason=attempt.reason,
                checks=attempt.checks,
                reopened=attempt.reopened,
                refreshed=attempt.refreshed,
            )
        return result

    def duplicate(self, body: str) -> bool:
        fingerprint = digest(body)
        for e, status in self.snapshot.statuses:
            if status != "saved":
                continue
            path = archive_path(self.directory, e)
            info = path.stat()
            stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            cached = self._hashes.get(e)
            if not cached or cached[0] != stamp:
                text = verified_body(e, path.read_text(encoding="utf-8"))
                cached = self._hashes[e] = (stamp, digest(text))
            if cached[1] == fingerprint:
                return True
        return False

    def event(self, payload: str) -> dict[str, Any]:
        started = time.monotonic()
        item = json.loads(payload)
        if not isinstance(item, dict) or not isinstance(item.get("fsid"), str):
            raise ValueError("请提交清单内的文件 ID。")
        if item.get("seq") != self.seq:
            # A browser can replay the previous POST after a missed response.
            if self.last and sha256(payload.encode()).hexdigest() == self._last_payload:
                return self.last
            raise ValueError("当前页面已过期，请重新读取续跑队列。")
        key = item["fsid"]
        episode = next((e for e in self.window.episodes if e.fsid == key), None)
        if episode is None:
            raise ValueError("课节不在本轮队列内，请重新读取进度。")
        receipt: dict[str, Any] = {}
        publish = False
        with journal(self.directory) as items:
            self.snapshot.inspect(self.episodes)
            status = dict(self.snapshot.statuses)[episode]
            if status == "saved":
                # Lost POST receipt. Verify equality on replay, never reuse text on a new ID.
                body = item.get("body")
                if isinstance(body, str):
                    save_transcript(self.directory, episode, body)
                items.pop(key, None)
                receipt = {"fsid": key, "status": "already_saved"}
                publish = True
            elif (self.plan()["next"] or {}).get("fsid") != key:
                raise ValueError("队列已变化，请先重新读取当前课节。")
            else:
                reason = item.get("state")
                if reason == "closed":
                    attempt = items.get(key)
                    if not attempt or attempt.action != "reopen":
                        raise ValueError("当前课节未要求重开。")
                    attempt.action = "locate"
                    receipt = {"fsid": key, "status": "locate"}
                elif reason not in ("blank", "stale", "no_entry", "switch", "incomplete", "ready"):
                    raise ValueError("无效的播放器观察结果。")
                if reason != "switch" and item.get("title") != episode.title:
                    raise ValueError("播放器标题不符，请回到原目录。")
                if reason == "ready":
                    body = item.get("body")
                    if item.get("panel") != key or not isinstance(body, str):
                        raise ValueError("文稿面板文件 ID 不匹配。")
                    if (
                        item.get("complete") is not True
                        or not body.strip()
                        or not re.search(r"[。！？.!?”」』）)]$", body.strip())
                        or body.strip().endswith("...")
                    ):
                        reason = "incomplete"
                    elif self.duplicate(body):
                        reason = "duplicate"
                    else:
                        saved = save_transcript(self.directory, episode, body)
                        items.pop(key, None)
                        hint = self.window.hints.get(key)
                        receipt = {
                            "status": "saved",
                            "fsid": key,
                            "characters": saved["characters"],
                            "mcp_text_match": digest(body) == hint.digest
                            if hint and hint.digest
                            else None,
                        }
                        duration = item.get("duration_s")
                        if type(duration) is int and 0 < duration <= 86400:
                            receipt["duration_s"] = duration
                        publish = True
                if reason not in ("ready", "closed"):
                    attempt = items.setdefault(key, Attempt())
                    observe(attempt, reason, time.time(), item.get("observed_ms", 0))
                    publish = attempt.deferred
                    receipt = {
                        "fsid": key,
                        "status": "deferred" if publish else attempt.action,
                        "reason": reason,
                    }
        receipt["seq"] = self.seq
        self.seq = secrets.token_hex(12)
        self._last_payload = sha256(payload.encode()).hexdigest()
        self.last = receipt
        if publish:
            self.publish(receipt)
        receipt["save_ms"] = round((time.monotonic() - started) * 1000, 1)
        log_event(self.directory, receipt, item.get("timing"))
        return receipt

    def publish(self, receipt: dict[str, Any]) -> dict[str, Any]:
        try:
            refresh_progress(self.root, [(self.directory, self.episodes)], snapshot=self.snapshot)
        except (ValueError, OSError):
            self.snapshot.inspect(self.episodes)
            receipt["warning"] = "请运行 refresh_archive_progress 重建进度。"
        return receipt


def log_event(directory: Path, receipt: dict[str, Any], timing: object) -> None:
    # Never persist the transcript, local route, client-provided strings or sequence.
    fields = ("fsid", "status", "reason", "characters", "save_ms", "duration_s")
    row = {key: receipt[key] for key in fields if key in receipt}
    row["timestamp_ms"] = int(time.time() * 1000)
    if isinstance(timing, dict):
        for k in ("steps", "calls", "switch_ms", "blanks", "relocations", "elapsed_ms"):
            value = timing.get(k)
            if type(value) is int and 0 <= value <= 86_400_000:
                row[k] = value
    try:
        path = directory / ".baidu-timing.jsonl"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as log:
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        receipt["timing_warning"] = "记录耗时失败，归档回执仍有效。"
