"""Persist only the requested sequence. Reconcile actual files on every advance."""

import json
import re
from hashlib import sha256
from pathlib import Path
from typing import Any

from .archive import atomic_write, course_path, load_manifest
from .baidu import absolute_folder
from .progress import CourseSnapshot


def queue_status(
    root: Path, courses: list[dict[str, str]] | None, queue_id: str | None
) -> dict[str, Any]:
    parent = root / "采集队列"
    if parent.is_symlink() or (courses is None) == (queue_id is None):
        raise ValueError("请提供课程列表或已有队列编号，二选一。")
    if queue_id is not None:
        if not re.fullmatch("[0-9a-f]{24}", queue_id):
            raise ValueError("无效的队列编号。")
        file = parent / (queue_id + ".json")
        if file.is_symlink() or not file.is_file():
            raise ValueError("找不到原队列。")
        courses = json.loads(file.read_text(encoding="utf-8"))
    if not courses or not isinstance(courses, list):
        raise ValueError("队列不能为空。")
    seen: set[Path] = set()
    rows: list[dict[str, Any]] = []
    next_course = None
    for item in courses:
        if (
            not isinstance(item, dict)
            or set(item) - {"folder", "archive_name"}
            or not isinstance(item.get("folder"), str)
            or not all(isinstance(v, str) for v in item.values())
        ):
            raise ValueError("每门课程须指定 folder，可选 archive_name。")
        folder = absolute_folder(item["folder"])
        if folder == "/" or folder != item["folder"]:
            raise ValueError("请提供具体课程的标准绝对路径。")
        name = item.get("archive_name")
        directory = course_path(root, folder, name)
        if directory.resolve() in seen:
            raise ValueError("重复的归档目录。")
        seen.add(directory.resolve())
        row: dict[str, Any] = dict(item)
        rows.append(row)
        try:
            _, episodes = load_manifest(root, folder, name)
            snapshot = CourseSnapshot(directory)
            snapshot.inspect(episodes)
        except (ValueError, OSError):
            if queue_id is None:
                raise ValueError("新建队列前请先核对各课清单。") from None
            row["state"] = "blocked"
            continue
        row.update(
            total=len(episodes),
            saved=snapshot.saved,
            remaining=len(snapshot.pending),
            deferred=len(snapshot.deferred),
            review=snapshot.review,
        )
        if snapshot.pending:
            row["state"] = "pending"
            if next_course is None:
                next_course = item
        else:
            row["state"] = "complete" if snapshot.saved == len(episodes) else "review"
    payload = json.dumps(courses, ensure_ascii=False, sort_keys=True)
    identity = sha256(payload.encode()).hexdigest()[:24]
    if queue_id and queue_id != identity:
        raise ValueError("队列范围已变化，请重新核对。")
    parent.mkdir(parents=True, exist_ok=True)
    path = parent / (identity + ".json")
    if path.is_symlink():
        raise ValueError("队列路径异常。")
    if not path.exists():
        atomic_write(path, payload + "\n")
    elif path.read_text(encoding="utf-8") != payload + "\n":
        raise ValueError("已有同名队列，请重新核对。")
    return {
        "queue_id": identity,
        "courses": rows,
        "next": next_course,
        **{
            field: sum(row.get(field, 0) for row in rows)
            for field in ("total", "saved", "remaining", "deferred", "review")
        },
        "blocked": sum(row["state"] == "blocked" for row in rows),
        "complete": all(row["state"] == "complete" for row in rows),
    }
