"""Read-only Baidu lookup for just the pending player window."""

import asyncio
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote

from .archive import Episode
from .baidu import page_items, response_object, unpack_rows, upstream


@dataclass(frozen=True)
class Hint:
    filename: str
    source: str
    digest: str = ""
    mismatch: bool = False


def digest(text: str) -> str:
    return sha256("".join(text.split()).encode()).hexdigest()


def hints_for(
    folder: str, episodes: list[Episode], rows: list[dict[str, Any]], source: str
) -> dict[str, Hint]:
    targets = {e.fsid: e for e in episodes}
    hints: dict[str, Hint] = {}
    for row in rows:
        fsid = str(row.get("fsid"))
        episode = targets.get(fsid)
        if episode is None:
            continue
        name, path = row.get("filename"), row.get("path")
        if not isinstance(name, str) or not isinstance(path, str):
            continue
        expected = str(PurePosixPath(folder) / name)
        if (
            fsid in hints
            or (episode.md5 and row.get("md5") != episode.md5)
            or PurePosixPath(name).name != name
            or PurePosixPath(name).stem != episode.title
            or expected not in (path, unquote(path))
            or str(row.get("category")) != "1"
        ):
            hints[fsid] = Hint("", source, mismatch=True)
            continue
        # Baidu content can be subtitles or partial segments. Never substitute abstract.
        content = row.get("content")
        fingerprint = digest(content) if isinstance(content, str) and content.strip() else ""
        hints[fsid] = Hint(name, source, fingerprint)
    return hints


async def probe(folder: str, episodes: list[Episode]) -> dict[str, Hint]:
    """Reuse one connection for groups of at most ten IDs. Keep partial results."""
    if not episodes:
        return {}
    if len(episodes) > 100:
        raise ValueError("每轮最多核对 100 集。")
    found: dict[str, Hint] = {}
    try:
        async with upstream(timeout=12) as session:
            for offset in range(0, len(episodes), 10):
                group = episodes[offset : offset + 10]
                try:
                    async with asyncio.timeout(6):
                        result = await session.call_tool(
                            "file_meta", {"fsids": [int(e.fsid) for e in group]}
                        )
                        rows = unpack_rows(response_object(result))
                        found.update(hints_for(folder, group, rows, "file_meta"))
                except (ValueError, TimeoutError):
                    break
            missing = [e for e in episodes if e.fsid not in found]
            if missing:
                rows = await page_items(
                    session, "file_video_list", {"dir": folder}, wanted={e.fsid for e in missing}
                )
                found.update(hints_for(folder, missing, rows, "file_video_list"))
    except (OSError, ValueError, TimeoutError):
        # Retain verified rows on a partial failure. The player must still match title + ID.
        pass
    return found
