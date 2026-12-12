"""Codex-facing MCP tools for course discovery, capture and archiving."""

import argparse
import asyncio
import json
import logging
import time
from pathlib import Path, PurePosixPath
from typing import Any

from mcp.server.fastmcp import FastMCP

from .archive import (
    Episode,
    atomic_write,
    course_path,
    episodes_for,
    load_manifest,
    save_manifest,
)
from .baidu import absolute_folder, authorize, inventory, list_course, search_folders, walk_courses
from .audit import audit
from .batch import prepare_batch, read_batch, select_folder
from .capture import Capture
from .checkpoint import REASONS, journal
from .documents import candidates, capture_docs, discover
from .preflight import hints_for, probe
from .progress import COURSE_REPORT, PROJECT_REPORT, CourseSnapshot, refresh_progress
from .queue import queue_status


def build_server(root: Path) -> FastMCP:
    server = FastMCP("baidu-course-transcripts")
    capture: Capture | None = None
    batch_lock = asyncio.Lock()
    document_lock = asyncio.Lock()
    catalog: dict[str, tuple[float, list[dict[str, Any]]]] = {}

    async def find_course_folders(names: list[str], within: str = "/") -> list[dict[str, Any]]:
        """Find course folders by name. Duplicate exact matches return candidate paths."""
        return await search_folders(names, within)

    async def prepare_course_batch(
        names: list[str], within: str = "/", limit: int = 8, retry_unresolved: bool = False
    ) -> dict[str, Any]:
        """Resolve the next group of course names and save progress under a reusable batch ID."""
        async with batch_lock:
            return await prepare_batch(root, names, within, limit, retry_unresolved)

    async def resume_course_batch(
        batch_id: str, limit: int = 8, retry_unresolved: bool = False
    ) -> dict[str, Any]:
        """Resume saved searches by ID. Return counts and only the changed requests."""
        async with batch_lock:
            old = read_batch(root, batch_id)
            names = [item["query"] for item in old["requests"]]
            data = await prepare_batch(root, names, old["within"], limit, retry_unresolved)
            rows = data["requests"]
            return {
                "batch_id": data["batch_id"],
                "progress": data["progress"],
                "total": len(rows),
                "pending": sum(row["status"] == "pending" for row in rows),
                "resolved": sum(row["status"] == "resolved" for row in rows),
                "changed": [row for row, previous in zip(rows, old["requests"]) if row != previous],
            }

    async def choose_course_batch_folder(batch_id: str, name: str, folder: str) -> dict[str, Any]:
        """Remember a verified path from an ambiguous course's known candidates."""
        async with batch_lock:
            return select_folder(root, batch_id, name, folder)

    def course_batch_status(batch_id: str) -> dict[str, Any]:
        """Read a saved batch and reconcile its resolved folders with local archive manifests."""
        batch = read_batch(root, batch_id)
        courses: dict[str, dict[str, Any]] = {}
        for request in batch["requests"]:
            folder = request["path"]
            if folder is None or folder in courses:
                continue
            index = course_path(root, folder) / "课程树.json"
            if not index.is_file():
                courses[folder] = {"status": "not_scanned"}
                continue
            try:
                status = course_tree_status(folder)
            except (OSError, ValueError, KeyError, TypeError):
                courses[folder] = {"status": "needs_review"}
                continue
            count = status["total"]
            state = "empty" if count == 0 else ("complete" if count == status["saved"] else "in_progress")
            courses[folder] = {"status": state, **status}
        return {**batch, "folders": courses}

    async def scan_course_tree(folder: str) -> dict[str, Any]:
        """Recursively inventory the selected folder and preserve original course hierarchy."""
        folder = absolute_folder(folder)
        courses = await walk_courses(folder)
        outer = course_path(root, folder)
        tree_file = outer / "课程树.json"
        if tree_file.exists():
            previous = json.loads(tree_file.read_text(encoding="utf-8"))
            if previous["folder"] != folder or set(previous["courses"]) - courses.keys():
                raise ValueError("扫描结果与原课程树不符，已保留原索引。请核对缺失目录后重试。")
        reports = []
        for path, rows in courses.items():
            directory = course_path(root, path)
            episodes = episodes_for(rows)
            save_manifest(directory, path, episodes)
            reports.append((directory, episodes))
        outer.mkdir(parents=True, exist_ok=True)
        index = {"folder": folder, "courses": sorted(courses)}
        atomic_write(
            tree_file,
            json.dumps(index, ensure_ascii=False, indent=2) + "\n",
            replace=True,
        )
        refresh_progress(root, reports)
        return course_tree_status(folder)

    def course_tree_status(folder: str) -> dict[str, Any]:
        """Summarize the indexed folders, each with a local manifest and per-course counts."""
        folder = absolute_folder(folder)
        outer = course_path(root, folder)
        index = outer / "课程树.json"
        if not index.is_file():
            raise ValueError("请先扫描该外层课程目录。")
        manifest = json.loads(index.read_text(encoding="utf-8"))
        if manifest["folder"] != folder:
            raise ValueError("该课程树索引属于另一个网盘目录。")
        results = []
        for path in manifest["courses"]:
            if not PurePosixPath(path).is_relative_to(folder):
                raise ValueError("课程树索引包含外层目录之外的路径。")
            status = course_status(path)
            results.append(
                {
                    "folder": path,
                    "directory": status["directory"],
                    "total": status["total"],
                    "saved": status["saved"],
                }
            )
        return {
            "directory": str(outer),
            "courses": results,
            "total": sum(row["total"] for row in results),
            "saved": sum(row["saved"] for row in results),
        }

    async def scan_course(folder: str, archive_name: str | None = None) -> dict[str, Any]:
        """List one absolute Baidu course folder. archive_name reuses a folder under --output."""
        directory = course_path(root, folder, archive_name)
        episodes = episodes_for(await list_course(folder))
        save_manifest(directory, folder, episodes)
        refresh_progress(root, [(directory, episodes)])
        return course_status(folder, archive_name)

    def course_status(
        folder: str, archive_name: str | None = None, pending_limit: int | None = None,
    ) -> dict[str, Any]:
        """Report all episodes, or only the first pending_limit missing episodes with counts."""
        if pending_limit is not None and not 1 <= pending_limit <= 100:
            raise ValueError("待保存课节数量须在 1 至 100 之间。")
        directory, episodes = load_manifest(root, folder, archive_name)
        snapshot = CourseSnapshot(directory)
        snapshot.inspect(episodes)
        rows = [
            {
                "fsid": e.fsid,
                "title": e.title,
                "filename": e.filename,
                "status": status,
                **({"deferred": snapshot.deferred[e.fsid]} if e.fsid in snapshot.deferred else {}),
            }
            for e, status in snapshot.statuses
        ]
        pending = [row for row in rows if row["status"] == "missing" and "deferred" not in row]
        return {
            "directory": str(directory),
            "total": len(rows),
            "missing": len(pending) + len(snapshot.deferred),
            "deferred": len(snapshot.deferred),
            "review": sum(row["status"] in ("conflict", "unverified") for row in rows),
            "next": pending[0] if pending else None,
            "saved": sum(row["status"] == "saved" for row in rows),
            "progress": str(directory / COURSE_REPORT),
            "overview": str(root / PROJECT_REPORT),
            "episodes": rows if pending_limit is None else pending[:pending_limit],
        }

    def refresh_archive_progress() -> dict[str, str]:
        """Rebuild local Markdown progress from all course manifests and actual files."""
        return {"overview": str(refresh_progress(root))}

    def start_capture(folder: str, archive_name: str | None = None) -> dict[str, Any]:
        """Start local single and batch forms for text from the visible player."""
        nonlocal capture
        directory, episodes = load_manifest(root, folder, archive_name)
        if (capture is None or capture.snapshot.directory != directory
                or capture.episodes != episodes or capture.course != folder):
            stop_capture()
            capture = Capture(directory, episodes, root)
        with capture.lock:
            return capture_info(capture, directory, episodes)

    def capture_info(capture: Capture, directory: Path, episodes: list[Episode]) -> dict[str, Any]:
        status = capture.snapshot
        warning = ""
        try:
            refresh_progress(root, [(directory, episodes)], snapshot=status)
        except (ValueError, OSError):
            status.inspect(episodes)
            warning = "进度文档暂未更新，请核对同名文档与目录权限。"
        pending = status.pending
        return {
            "url": capture.url, "batch_url": capture.batch_url, "directory": str(directory),
            "total": len(episodes), "saved": status.saved, "missing": len(pending) + len(status.deferred),
            "deferred": len(status.deferred),
            "review": status.review, "warning": warning,
            "next": {"fsid": pending[0].fsid, "title": pending[0].title} if pending else None,
        }

    async def resume_capture(
        folder: str,
        archive_name: str | None = None,
        limit: int = 10,
        retry_ids: list[str] | None = None,
        check_remote: bool = True,
        check_documents: bool = True,
        sync: bool = False,
    ) -> dict[str, Any]:
        """Plan 1–100 pending lessons. Set sync=True for a fresh, single-pass inventory.
        Default is local resume with remote identity checks. Only retry_ids requeue deferred IDs.
        """
        started = time.monotonic()
        if not 1 <= limit <= 100:
            raise ValueError("每轮处理 1 至 100 集。")
        folder = absolute_folder(folder)
        listing_rows = None
        added = 0
        if sync:
            if not check_remote or retry_ids:
                raise ValueError("同步需联网，暂缓重试请在同步后单独进行。")
            directory = course_path(root, folder, archive_name)
            listing_rows = await inventory(folder)
            proposed = episodes_for([r for r in listing_rows if str(r["category"]) == "1"])
            verified = hints_for(folder, proposed, listing_rows, "file_list")
            if len(verified) != len(proposed) or any(h.mismatch for h in verified.values()):
                raise ValueError("视频列表身份不一致，未修改原清单。")
            before = (
                load_manifest(root, folder, archive_name)[1]
                if (directory / "课程清单.json").exists()
                else []
            )
            save_manifest(directory, folder, proposed)
            added = len(proposed) - len(before)
            catalog.pop(folder, None)
        directory, episodes = load_manifest(root, folder, archive_name)
        snapshot = CourseSnapshot(directory)
        snapshot.inspect(episodes)
        if retry_ids:
            if not set(retry_ids).issubset(snapshot.deferred):
                raise ValueError("只能重试当前课程已暂缓的文件 ID。")
            with journal(directory) as items:
                for key in retry_ids:
                    items.pop(key, None)
            snapshot.inspect(episodes)
        window = snapshot.pending[:limit]

        async def lookup_documents() -> tuple[str, list[dict[str, Any]]]:
            if not (window and check_documents and check_remote):
                return "skipped", []
            if listing_rows is not None:
                return "ok", [r for r in listing_rows if str(r["category"]) == "4"]
            try:
                if folder not in catalog or time.monotonic() - catalog[folder][0] > 300:
                    catalog[folder] = (time.monotonic(), await discover(folder))
                return "ok", catalog[folder][1]
            except (OSError, ValueError, TimeoutError):
                return "unavailable", []

        async with asyncio.TaskGroup() as group:
            listing = group.create_task(lookup_documents())
            if listing_rows is not None:
                hints = hints_for(folder, window, listing_rows, "file_list")
            else:
                hints = await probe(folder, window) if check_remote and window else {}
        check, rows = listing.result()
        docs = candidates(folder, window, hints, rows)
        docs = [
            doc
            for doc in docs
            if sum(e.title == PurePosixPath(doc["filename"]).stem for e in episodes) == 1
        ]
        if load_manifest(root, folder, archive_name) != (directory, episodes):
            raise ValueError("查询期间清单发生变化，请重新续跑。")
        info = start_capture(folder, archive_name)
        assert capture is not None
        with capture.lock:
            queue = capture.player
            queue.prepare(window, hints)
            if any(h.mismatch for h in hints.values()):
                warning = queue.publish({}).get("warning")
                if warning:
                    info["warning"] = warning
            plan = queue.plan()
            deferred = queue.snapshot.deferred
            eligible = set(queue.snapshot.pending)
            return {
                **info,
                **plan,
                "player_url": capture.player_url,
                "folder": folder,
                "pending_ids": [e.fsid for e in window if e in eligible],
                "documents": [doc for doc in docs if doc["fsid"] in {e.fsid for e in eligible}],
                "document_check": check,
                "added": added,
                "prepare_ms": round((time.monotonic() - started) * 1000),
                "issues": [{"fsid": k, "reason": REASONS[v]} for k, v in deferred.items()][:10],
                "remote": {
                    "requested": len(window) if check_remote else 0,
                    "verified": sum(not h.mismatch for h in hints.values()),
                    "text_candidates": sum(bool(h.digest) for h in hints.values()),
                    "unavailable": len(window) - len(hints) if check_remote else 0,
                    "mismatch": sum(h.mismatch for h in hints.values()),
                    "sources": sorted({h.source for h in hints.values()}),
                },
            }

    async def capture_documents(
        folder: str,
        documents: dict[str, str],
        archive_name: str | None = None,
        expected_sha256: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Read 1-5 verified same-folder documents by video ID -> document ID.
        Save only with independent whitespace-free SHA-256 by video ID. Otherwise return a preview.
        Reuse the same arguments while running. Resume the player queue after saving.
        """
        async with document_lock:
            directory, episodes = load_manifest(root, folder, archive_name)
            return await capture_docs(
                root, directory, folder, episodes, documents, expected_sha256 or {}
            )

    def audit_course(folder: str, archive_name: str | None = None) -> dict[str, Any]:
        """Read-only text, duration, overlap and timing review. Never edits or rejects a draft."""
        return audit(*load_manifest(root, folder, archive_name))

    async def capture_queue(
        courses: list[dict[str, str]] | None = None, queue_id: str | None = None,
        start: bool = False, limit: int = 100,
    ) -> dict[str, Any]:
        """Create an ordered queue of scanned folders, or resume by queue_id.
        Each course has folder and optional archive_name. start=True prepares the next player.
        """
        if not 1 <= limit <= 100:
            raise ValueError("每轮处理 1 至 100 集。")
        status = queue_status(root, courses, queue_id)
        # Advance past a fully deferred window, but bound both remote lookups
        # and the total number of IDs considered by this call.
        remaining = limit
        for _ in range(3):
            if not start or not status["next"] or not remaining:
                break
            item = status["next"]
            job = await resume_capture(item["folder"], item.get("archive_name"), remaining)
            if job["remote"]["mismatch"] or not job["next"]:
                status = queue_status(root, None, status["queue_id"])
            if job["next"]:
                status["job"] = job
                break
            remaining -= job["remote"]["requested"]
        status["refill"] = bool(start and status["next"] and "job" not in status)
        return status

    def stop_capture() -> str:
        """Close the temporary local capture form."""
        nonlocal capture
        if capture is not None:
            capture.close()
            capture = None
        return "已关闭"

    for tool in (
        find_course_folders,
        prepare_course_batch,
        resume_course_batch,
        choose_course_batch_folder,
        course_batch_status,
        scan_course_tree,
        course_tree_status,
        scan_course,
        course_status,
        refresh_archive_progress,
        start_capture,
        resume_capture,
        capture_documents,
        audit_course,
        capture_queue,
        stop_capture,
    ):
        server.add_tool(tool)
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="百度网盘课程文稿归档 MCP")
    parser.add_argument("action", choices=["serve", "authorize"])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.action == "authorize":
        try:
            authorize()
        except (ValueError, OSError) as error:
            parser.exit(1, f"{error}\n")
        print("百度网盘凭证已保存在本机。")
        return
    if args.output is None:
        parser.error("serve 需要 --output 指定本地归档目录")
    # HTTP debug logs can include the official SSE URL and credential.
    logging.disable(logging.CRITICAL)
    build_server(args.output.expanduser().resolve()).run()


if __name__ == "__main__":
    main()
