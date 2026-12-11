"""Read-only client for the official Baidu Netdisk MCP endpoint."""

import asyncio
import getpass
import json
import os
import re
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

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


async def list_course(folder: str) -> list[dict[str, Any]]:
    if not folder.startswith("/") or folder.strip("/") == "":
        raise ValueError("请指定一个课程的网盘绝对路径。")
    endpoint = ENDPOINT + "?" + urlencode({"access_token": credential()})
    videos: dict[str, dict[str, Any]] = {}
    try:
        async with asyncio.timeout(90), sse_client(endpoint) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                for page in range(1, 501):
                    reply = await session.call_tool(
                        "file_video_list", {"dir": folder, "page": page}
                    )
                    data = response_object(reply)["data"]
                    rows = data["list"] if isinstance(data, dict) else data
                    if not isinstance(rows, list):
                        raise ValueError("课程分页返回了无法识别的列表。")
                    if not rows:
                        return list(videos.values())
                    batch = {str(row["fsid"]): row for row in rows}
                    if not batch.keys() - videos.keys():
                        raise ValueError("百度返回了重复分页，课程清单可能不完整。")
                    videos.update(batch)
    except ValueError:
        raise
    except Exception:
        raise ValueError(
            "百度官方 MCP 连接失败。请检查凭证是否已获网盘权限、是否失效，及网络连接。"
        ) from None
    raise ValueError("课程分页超过本次调用上限，请按子目录处理。")
