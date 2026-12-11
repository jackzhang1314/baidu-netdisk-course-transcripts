"""Codex-facing MCP tools for course discovery, capture and archiving."""

import argparse
import json
import logging
from pathlib import Path, PurePosixPath
from typing import Any

from mcp.server.fastmcp import FastMCP

from .archive import (
    archive_status,
    atomic_write,
    course_path,
    episodes_for,
    load_manifest,
    save_manifest,
)
from .baidu import absolute_folder, authorize, list_course, search_folders, walk_courses
from .capture import Capture


def build_server(root: Path) -> FastMCP:
    server = FastMCP("baidu-course-transcripts")
    capture: Capture | None = None

    async def find_course_folders(names: list[str], within: str = "/") -> list[dict[str, Any]]:
        """Find course folders by name. Duplicate exact matches return candidate paths."""
        return await search_folders(names, within)

    async def scan_course_tree(folder: str) -> dict[str, Any]:
        """Recursively inventory the selected folder and preserve original course hierarchy."""
        folder = absolute_folder(folder)
        courses = await walk_courses(folder)
        for path, rows in courses.items():
            save_manifest(course_path(root, path), path, episodes_for(rows))
        outer = course_path(root, folder)
        outer.mkdir(parents=True, exist_ok=True)
        index = {"folder": folder, "courses": sorted(courses)}
        atomic_write(
            outer / "课程树.json",
            json.dumps(index, ensure_ascii=False, indent=2) + "\n",
            replace=True,
        )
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
        return course_status(folder, archive_name)

    def course_status(folder: str, archive_name: str | None = None) -> dict[str, Any]:
        """Report saved, missing, unverified legacy, or conflicting Markdown per episode."""
        directory, episodes = load_manifest(root, folder, archive_name)
        rows = [
            {
                "fsid": e.fsid,
                "title": e.title,
                "filename": e.filename,
                "status": archive_status(directory, e),
            }
            for e in episodes
        ]
        return {
            "directory": str(directory),
            "total": len(rows),
            "saved": sum(row["status"] == "saved" for row in rows),
            "episodes": rows,
        }

    def start_capture(folder: str, archive_name: str | None = None) -> dict[str, str]:
        """Start local single and batch forms for text from the visible player."""
        nonlocal capture
        directory, episodes = load_manifest(root, folder, archive_name)
        stop_capture()
        capture = Capture(directory, episodes)
        return {"url": capture.url, "batch_url": capture.batch_url, "directory": str(directory)}

    def stop_capture() -> str:
        """Close the temporary local capture form."""
        nonlocal capture
        if capture is not None:
            capture.close()
            capture = None
        return "已关闭"

    for tool in (
        find_course_folders,
        scan_course_tree,
        course_tree_status,
        scan_course,
        course_status,
        start_capture,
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
