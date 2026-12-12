"""Persist course-name lookup checkpoints between MCP calls."""

import asyncio
import json
import re
from hashlib import sha256
from pathlib import Path
from typing import Any

from .archive import atomic_write
from .baidu import absolute_folder, search_folders
from .progress import label, refresh_progress, write_report

BATCH_STATUS = {
    "pending": "待查找", "resolved": "已定位", "missing": "未找到",
    "search_error": "查找失败，可重试", "ambiguous": "重名待核对",
}


SEARCH_WORKERS = 3


def batch_file(root: Path, batch_id: str) -> Path:
    if not re.fullmatch("[0-9a-f]{24}", batch_id):
        raise ValueError("批次编号无效。")
    path = root / "批量任务" / f"{batch_id}.json"
    if not path.resolve().is_relative_to(root):
        raise ValueError("批次文件不在归档目录内。")
    return path


def read_batch(root: Path, batch_id: str) -> dict[str, Any]:
    path = batch_file(root, batch_id)
    if not path.is_file():
        raise ValueError("找不到该课程批次。")
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def write_batch(path: Path, data: dict[str, Any]) -> None:
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", replace=True)


def publish_batch(root: Path, path: Path, data: dict[str, Any]) -> Path:
    report = path.with_suffix(".md")
    rows = ["# 课程批次查找进度", "", f"批次编号为 `{data['batch_id']}`。", "",
            "| 课程 | 查找状态 | 网盘目录 |", "| --- | --- | --- |"]
    for entry in data["requests"]:
        folder = label(entry["path"] or "")
        rows.append(f"| {label(entry['query'])} | {BATCH_STATUS[entry['status']]} | {folder} |")
    write_report(report, rows)
    refresh_progress(root, [])
    return report


def select_folder(root: Path, batch_id: str, name: str, folder: str) -> dict[str, Any]:
    data = read_batch(root, batch_id)
    folder = absolute_folder(folder)
    for entry in data["requests"]:
        if entry["query"] != name.strip():
            continue
        if entry["status"] != "ambiguous" or folder not in (item["path"] for item in entry["candidates"]):
            raise ValueError("请选择该课程的一个重名候选路径。")
        entry.update(status="resolved", path=folder)
        path = batch_file(root, batch_id)
        write_batch(path, data)
        publish_batch(root, path, data)
        return {"batch_id": batch_id, **entry}
    raise ValueError("该课程不在当前批次。")


async def prepare_batch(
    root: Path, names: list[str], within: str, limit: int, retry_unresolved: bool
) -> dict[str, Any]:
    names = list(dict.fromkeys(name.strip() for name in names))
    within = absolute_folder(within)
    if not names or any(not name or "/" in name for name in names):
        raise ValueError("请提供一个或多个文件夹名称。")
    if not 1 <= limit <= 12:
        raise ValueError("单次检索数量须在 1 至 12 之间。")
    identity = json.dumps([within, sorted(names)], ensure_ascii=False)
    batch_id = sha256(identity.encode("utf-8")).hexdigest()[:24]
    path = batch_file(root, batch_id)
    data = read_batch(root, batch_id) if path.is_file() else {
        "batch_id": batch_id,
        "within": within,
        "requests": [
            {"query": name, "status": "pending", "path": None, "candidates": []}
            for name in names
        ],
    }
    requests = data["requests"]
    todo = [entry for entry in requests if entry["status"] == "pending"]
    if retry_unresolved:
        unresolved = [
            entry for entry in requests if entry["status"] in ("search_error", "missing", "ambiguous")
        ]
        todo.extend(sorted(unresolved, key=lambda entry: entry.get("attempts", 0)))
    path.parent.mkdir(parents=True, exist_ok=True)
    write_batch(path, data)
    remaining = iter(todo[:limit])

    async def worker() -> None:
        for entry in remaining:
            try:
                async with asyncio.timeout(10):
                    result, = await search_folders([entry["query"]], within)
            except (ValueError, TimeoutError, OSError):
                # Keep previously verified candidates available through a transient failure.
                if entry["status"] != "ambiguous":
                    entry.update(status="search_error", path=None, candidates=[])
            else:
                entry.update(result)
            entry["attempts"] = entry.get("attempts", 0) + 1
            # No await between mutation and atomic checkpoint. Keep request order on disk.
            write_batch(path, data)

    try:
        async with asyncio.timeout(40), asyncio.TaskGroup() as group:
            for _ in range(min(SEARCH_WORKERS, limit, len(todo))):
                group.create_task(worker())
    except TimeoutError:
        # The next call resumes at the last name that was written.
        pass
    report = publish_batch(root, path, data)
    return {"file": str(path), "progress": str(report), **data}
