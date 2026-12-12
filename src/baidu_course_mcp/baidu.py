"""Read-only client for the official Baidu Netdisk MCP endpoint."""

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import getpass
import json
import os
import re
import sys
import unicodedata
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.types import CallToolResult, TextContent

CREDENTIAL = Path.home() / ".config" / "baidu-netdisk-mcp" / "access_token"
ENDPOINT = "https://mcp-pan.baidu.com/sse"
TOKEN = re.compile(r"[A-Za-z0-9._~-]+")


def parse_credential(value: str) -> str:
    value = value.strip()
    if value.startswith("https://"):
        url = urlsplit(value)
        if url.netloc != "openapi.baidu.com":
            raise ValueError("请使用百度官方授权结果页。")
        value = (parse_qs(url.query) | parse_qs(url.fragment)).get("access_token", [""])[0]
    if not TOKEN.fullmatch(value):
        raise ValueError("未识别到 Access Token。")
    return value


def credential() -> str:
    token = os.environ.get("BAIDU_NETDISK_ACCESS_TOKEN")
    if token:
        return parse_credential(token)
    if not CREDENTIAL.is_file():
        raise ValueError("缺少百度网盘凭证。请按 README 的授权步骤运行 authorize。")
    if os.name == "posix" and CREDENTIAL.stat().st_mode & 0o077:
        raise ValueError("百度凭证文件权限须仅当前用户可读写（0600）。")
    return parse_credential(CREDENTIAL.read_text(encoding="utf-8"))


def authorize() -> None:
    if not sys.stdin.isatty():
        raise ValueError("请在本机交互式终端运行 authorize，或设置凭证环境变量。")
    token = parse_credential(getpass.getpass("粘贴百度授权结果网址或 Token（输入隐藏）："))
    CREDENTIAL.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=CREDENTIAL.parent, delete=False
    ) as output:
        temporary = Path(output.name)
        try:
            output.write(token + "\n")
            output.close()
            os.replace(temporary, CREDENTIAL)
        finally:
            temporary.unlink(missing_ok=True)


def response_object(result: CallToolResult) -> dict[str, Any]:
    if result.isError:
        raise ValueError("百度网盘 MCP 拒绝了请求。请核对路径、授权和账户。")
    data: Any = result.structuredContent
    if not data:
        for block in result.content:
            if isinstance(block, TextContent):
                data = json.loads(block.text)
                break
    if not isinstance(data, dict):
        raise ValueError("百度网盘 MCP 返回了无法识别的响应。")
    if data.get("errno") != 0:
        raise ValueError(f"百度网盘请求失败（错误码 {data.get('errno', '未知')}）。")
    return data


def absolute_folder(folder: str) -> str:
    if not folder.startswith("/") or folder.startswith("//") or ".." in folder.split("/"):
        raise ValueError("请指定有效的网盘绝对目录。")
    return str(PurePosixPath(folder))


@asynccontextmanager
async def upstream(timeout: float = 90) -> AsyncIterator[ClientSession]:
    endpoint = ENDPOINT + "?" + urlencode({"access_token": credential()})
    try:
        async with asyncio.timeout(timeout), sse_client(endpoint) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                yield session
    except ValueError:
        raise
    except Exception:
        raise ValueError(
            "百度官方 MCP 请求失败。请检查凭证、网络和目录，或将较大的目录分批处理。"
        ) from None


def unpack_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    payload = data.get("data", data)
    rows = payload.get("list") if isinstance(payload, dict) else payload
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("百度网盘返回了无法识别的文件列表。")
    return rows


async def page_items(
    session: ClientSession, tool: str, args: dict[str, Any], search: bool = False,
    *, wanted: set[str] | None = None,
) -> list[dict[str, Any]]:
    items: dict[str, dict[str, Any]] = {}
    for page in range(1, 501):
        result = response_object(
            await session.call_tool(tool, {**args, "page": str(page) if search else page})
        )
        rows = unpack_rows(result)
        payload = result.get("data")
        more = result.get("has_more")
        if more is None and isinstance(payload, dict):
            more = payload.get("has_more")
        if not rows:
            if more in (1, "1"):
                raise ValueError("百度返回空页但标记还有下一页，请重新扫描。")
            return list(items.values())
        if any(not str(row.get("fsid")).isdecimal() for row in rows):
            raise ValueError("百度返回了缺少有效文件 ID 的记录，请重新扫描。")
        batch = {str(row["fsid"]): row for row in rows}
        if len(batch) != len(rows) or any(
            items[key].get(field) != batch[key].get(field)
            for key in items.keys() & batch.keys()
            for field in ("filename", "path", "md5", "category")
        ):
            raise ValueError("分页期间网盘记录发生冲突，请重新核对。")
        if not batch.keys() - items.keys():
            raise ValueError("百度返回了重复分页，文件清单可能不完整。")
        items.update(batch)
        if (wanted and wanted.issubset(items)) or more in (0, "0", False):
            return list(items.values())
    raise ValueError("分页超过本次调用上限，请指定更小的目录范围。")


async def list_course(folder: str) -> list[dict[str, Any]]:
    folder = absolute_folder(folder)
    if folder == "/":
        raise ValueError("请指定一个课程的网盘绝对路径。")
    async with upstream() as session:
        return await page_items(session, "file_video_list", {"dir": folder})


def _normal_name(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def folder_candidates(query: str, rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    candidates = []
    needle = _normal_name(query)
    for row in rows:
        if str(row.get("isdir")) != "1" and str(row.get("category")) != "6":
            continue
        value = row.get("path")
        if not isinstance(value, str):
            continue
        path = absolute_folder(unquote(value))
        name = PurePosixPath(path).name
        normalized = _normal_name(name)
        if needle in normalized:
            rank = "exact" if normalized == needle else "partial"
            candidates.append({"path": path, "name": name, "match": rank})
    unique = {row["path"]: row for row in candidates}
    return sorted(unique.values(), key=lambda row: (row["match"] != "exact", row["path"]))


async def search_folders(names: list[str], within: str = "/") -> list[dict[str, Any]]:
    within = absolute_folder(within)
    if not names or any(not name.strip() or "/" in name for name in names):
        raise ValueError("请提供一个或多个文件夹名称。")
    results = []
    async with upstream() as session:
        for name in dict.fromkeys(value.strip() for value in names):
            rows = await page_items(
                session, "file_keyword_search", {"dir": within, "key": name, "num": "50"}, True
            )
            candidates = [
                item
                for item in folder_candidates(name, rows)
                if PurePosixPath(item["path"]).is_relative_to(within)
            ]
            exact = [item for item in candidates if item["match"] == "exact"]
            choices = exact or candidates
            results.append(
                {
                    "query": name,
                    "path": choices[0]["path"] if len(choices) == 1 else None,
                    "status": "resolved"
                    if len(choices) == 1
                    else ("ambiguous" if choices else "missing"),
                    "candidates": candidates,
                }
            )
    return results


async def walk_courses(folder: str) -> dict[str, list[dict[str, Any]]]:
    folder = absolute_folder(folder)
    if folder == "/":
        raise ValueError("请先选择课程外层目录。")
    pending = deque([folder])
    seen = {folder}
    found = {}
    async with upstream(timeout=240) as session:
        while pending:
            path = pending.popleft()
            rows = await page_items(session, "file_list", {"dir": path})
            videos = []
            for row in rows:
                category = str(row.get("category"))
                child = absolute_folder(unquote(str(row["path"])))
                if str(PurePosixPath(child).parent) != path:
                    raise ValueError("网盘返回了当前课程目录之外的文件，无法核对目录结构。")
                if category == "6" or str(row.get("isdir")) == "1":
                    if child not in seen:
                        pending.append(child)
                        seen.add(child)
                elif category == "1":
                    videos.append(row)
            if videos:
                found[path] = videos
    return found


async def inventory(folder: str) -> list[dict[str, Any]]:
    """Read a single course once, retaining only fields needed for reconciliation."""
    folder = absolute_folder(folder)
    if folder == "/":
        raise ValueError("请指定一个具体课程目录。")
    async with upstream(timeout=45) as session:
        rows = await page_items(session, "file_list", {"dir": folder})
    return [row for row in rows if str(row.get("category")) in ("1", "4")]
