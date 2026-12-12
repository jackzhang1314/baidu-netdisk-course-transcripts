"""Course-local recovery journal. Saved Markdown remains authoritative."""

import fcntl
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from .archive import atomic_write

FILE = ".baidu-player.json"
REASONS = {
    "no_entry": "播放器未提供文稿入口",
    "blank": "文稿暂未加载",
    "stale": "文稿面板仍属其他课节",
    "switch": "选集未切换到目标",
    "incomplete": "需复制全文核对",
    "changed": "网盘目录或文件身份变化",
    "duplicate": "正文与其他课节重复，待核对",
}


@dataclass
class Attempt:
    reason: str = ""
    checks: int = 0
    since: float = 0
    refreshed: bool = False
    reopened: bool = False
    deferred: bool = False
    action: str = "locate"


def read_attempts(directory: Path) -> dict[str, Attempt]:
    path = directory / FILE
    if path.is_symlink():
        raise ValueError("续跑记录路径异常。")
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["version"] != 1 or not isinstance(data["attempts"], dict):
            raise ValueError
        items = {key: Attempt(**item) for key, item in data["attempts"].items()}
        for key, item in items.items():
            if (
                not key.isdecimal()
                or item.reason not in REASONS
                or item.action not in ("locate", "wait", "refresh", "reopen")
                or type(item.checks) is not int
                or not 0 <= item.checks <= 3
                or not isinstance(item.since, (float, int))
                or not all(
                    isinstance(b, bool) for b in (item.refreshed, item.reopened, item.deferred)
                )
            ):
                raise ValueError
        return items
    except (TypeError, KeyError, ValueError) as exc:
        raise ValueError("续跑记录损坏，请保留原文件并检查 .baidu-player.json。") from exc


@contextmanager
def journal(directory: Path) -> Iterator[dict[str, Attempt]]:
    with (directory / ".baidu-player.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        items = read_attempts(directory)
        yield items
        data = {"version": 1, "attempts": {k: asdict(v) for k, v in items.items()}}
        atomic_write(directory / FILE, json.dumps(data, ensure_ascii=False) + "\n", replace=True)


def observe(attempt: Attempt, reason: str, now: float, observed_ms: int = 0) -> None:
    """Consume a bounded observation budget. No sleep, even when the UI has stalled."""
    if reason not in REASONS:
        raise ValueError("未知的文稿状态。")
    if not attempt.checks:
        # Credit a repeated local observation only within this retry phase.
        prior = min(5000, max(0, observed_ms)) if type(observed_ms) is int else 0
        attempt.since = now - prior / 1000
    attempt.checks += 1
    attempt.reason = reason
    attempt.action = "wait"
    if reason in ("incomplete", "changed", "duplicate"):
        attempt.deferred = True
    elif attempt.checks >= 3 or now - attempt.since >= 5:
        attempt.checks = 0
        if reason in ("blank", "stale") and not attempt.refreshed and not attempt.reopened:
            attempt.action = "refresh"
            attempt.refreshed = True
        elif not attempt.reopened:
            attempt.action = "reopen"
            attempt.reopened = True
        else:
            attempt.deferred = True
