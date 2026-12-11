"""Codex-facing MCP tools for course discovery, capture and archiving."""

import argparse
import logging
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from .archive import archive_status, course_path, episodes_for, load_manifest, save_manifest
from .baidu import authorize, list_course
from .capture import Capture


def build_server(root: Path) -> FastMCP:
    server = FastMCP("baidu-course-transcripts")
    capture: Capture | None = None

    async def scan_course(folder: str) -> dict[str, Any]:
        """Page through videos directly in one absolute Baidu Netdisk course folder."""
        directory = course_path(root, folder)
        episodes = episodes_for(await list_course(folder))
        save_manifest(directory, folder, episodes)
        return course_status(folder)

    def course_status(folder: str) -> dict[str, Any]:
        """Read the local manifest and report saved, missing or conflicting Markdown."""
        directory, episodes = load_manifest(root, folder)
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

    def start_capture(folder: str) -> dict[str, str]:
        """Start a local form for saving text from the visible player to the course folder."""
        nonlocal capture
        directory, episodes = load_manifest(root, folder)
        stop_capture()
        capture = Capture(directory, episodes)
        return {"url": capture.url, "directory": str(directory)}

    def stop_capture() -> str:
        """Close the temporary local capture form."""
        nonlocal capture
        if capture is not None:
            capture.close()
            capture = None
        return "已关闭"

    for tool in (scan_course, course_status, start_capture, stop_capture):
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
