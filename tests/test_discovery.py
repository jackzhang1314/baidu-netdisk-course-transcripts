import unittest
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, cast
from unittest.mock import AsyncMock, patch
from urllib.parse import quote

from mcp import ClientSession
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import CallToolResult

from baidu_course_mcp.baidu import folder_candidates, page_items, search_folders, walk_courses
from baidu_course_mcp.server import build_server


class FakeRemote:
    def __init__(self, tree: dict[str, list[dict[str, Any]]]) -> None:
        self.tree = tree
        self.called: list[str] = []

    async def call_tool(self, tool: str, args: dict[str, Any]) -> CallToolResult:
        path = args["dir"]
        self.called.append(path)
        rows = self.tree[path] if int(args["page"]) == 1 else []
        if tool == "file_keyword_search":
            result = {"errno": 0, "list": rows, "has_more": 0}
        else:
            result = {"errno": 0, "data": {"list": rows}}
        return CallToolResult(content=[], structuredContent=result)


def entry(path: str, fsid: str, category: int) -> dict[str, Any]:
    return {
        "path": quote(path, safe=""),
        "fsid": fsid,
        "filename": path.split("/")[-1],
        "category": category,
    }


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_walks_selected_branch_and_keeps_parent_videos(self) -> None:
        rows = {
            "/课程": [entry("/课程/系列甲", "1", 6), entry("/课程/引言.mp4", "2", 1)],
            "/课程/系列甲": [
                entry("/课程/系列甲/章节", "3", 6),
                entry("/课程/系列甲/课件.pdf", "4", 4),
            ],
            "/课程/系列甲/章节": [entry("/课程/系列甲/章节/第一集.mp4", "5", 1)],
        }
        remote = FakeRemote(rows)

        @asynccontextmanager
        async def connection(timeout: float = 90) -> AsyncIterator[ClientSession]:
            yield cast(ClientSession, remote)

        with patch("baidu_course_mcp.baidu.upstream", connection):
            found = await walk_courses("/课程")
        self.assertEqual(
            {p: [x["fsid"] for x in v] for p, v in found.items()},
            {"/课程": ["2"], "/课程/系列甲/章节": ["5"]},
        )
        self.assertEqual(set(remote.called), set(rows))

    async def test_duplicate_exact_names_do_not_auto_select(self) -> None:
        rows = [
            entry("/甲/课程", "1", 6),
            entry("/乙/课程", "2", 6),
            entry("/甲/课程课件.mp4", "3", 1),
            entry("/甲/课程扩展", "4", 6),
        ]
        remote = FakeRemote({"/": rows})

        @asynccontextmanager
        async def connection(timeout: float = 90) -> AsyncIterator[ClientSession]:
            yield cast(ClientSession, remote)

        with patch("baidu_course_mcp.baidu.upstream", connection):
            result = (await search_folders(["课程"]))[0]
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["path"])
        self.assertEqual(len(result["candidates"]), 3)
        self.assertEqual(folder_candidates("课程", rows)[0]["match"], "exact")

    async def test_mcp_tree_writes_manifests_to_original_folders(self) -> None:
        tree = {
            "/课程/系列甲": [entry("/课程/系列甲/第一集.mp4", "8", 1)],
            "/课程/系列乙/进阶": [entry("/课程/系列乙/进阶/第二集.mp4", "9", 1)],
        }
        with TemporaryDirectory() as output:
            root = Path(output).resolve()
            server = build_server(root)
            async with create_connected_server_and_client_session(server) as client:
                with patch("baidu_course_mcp.server.walk_courses", return_value=tree):
                    scan = await client.call_tool("scan_course_tree", {"folder": "/课程"})
                self.assertFalse(scan.isError, scan.content)
                result = await client.call_tool("course_tree_status", {"folder": "/课程"})
                self.assertFalse(result.isError, result.content)
            self.assertTrue((root / "课程" / "课程树.json").is_file())
            self.assertTrue((root / "课程/系列甲/课程清单.json").is_file())
            self.assertTrue((root / "课程/系列乙/进阶/课程清单.json").is_file())
            status = result.structuredContent
            self.assertIsNotNone(status)
            assert status is not None
            self.assertEqual(status["total"], 2)
            self.assertEqual({row["folder"] for row in status["courses"]}, set(tree))

    async def test_hundred_names_resume_across_servers_and_skip_a_failed_lookup(self) -> None:
        names = [f"课程{number:03}" for number in range(100)]
        calls = []
        fail_once = True

        async def search(names: list[str], within: str) -> list[dict[str, Any]]:
            nonlocal fail_once
            name, = names
            calls.append(name)
            if name == "课程002" and fail_once:
                fail_once = False
                raise ValueError("模拟网络中断")
            return [{"query": name, "path": f"/总目录/{name}", "status": "resolved", "candidates": []}]

        with TemporaryDirectory() as output, patch("baidu_course_mcp.batch.search_folders", search):
            root = Path(output).resolve()
            batch_id = ""
            for offset in range(0, 100, 10):
                async with create_connected_server_and_client_session(build_server(root)) as client:
                    reply = await client.call_tool(
                        "prepare_course_batch", {"names": names, "limit": 10}
                    )
                    self.assertFalse(reply.isError, reply.content)
                    data = reply.structuredContent
                    assert data is not None
                    batch_id = data["batch_id"]
                    self.assertEqual(len(calls), offset + 10)
            async with create_connected_server_and_client_session(build_server(root)) as client:
                status = await client.call_tool("course_batch_status", {"batch_id": batch_id})
                self.assertFalse(status.isError, status.content)
                state = status.structuredContent
                assert state is not None
                self.assertEqual(state["requests"][2]["status"], "search_error")
                self.assertEqual(len(state["folders"]), 99)
                retry = await client.call_tool(
                    "prepare_course_batch", {"names": names[::-1], "retry_unresolved": True}
                )
                self.assertFalse(retry.isError, retry.content)
                result = retry.structuredContent
                assert result is not None
                self.assertEqual(result["batch_id"], batch_id)
                self.assertTrue(all(row["status"] == "resolved" for row in result["requests"]))
                self.assertEqual(calls, names + [names[2]])

    async def test_explicit_pagination_and_inconsistent_empty_page(self) -> None:
        session = AsyncMock(spec=ClientSession)
        rows = [entry("/课程/视频.mp4", "8", 1)]
        session.call_tool.return_value = CallToolResult(
            content=[], structuredContent={"errno": 0, "data": {"list": rows, "has_more": "0"}}
        )
        self.assertEqual(await page_items(session, "file_list", {"dir": "/课程"}), rows)
        session.call_tool.assert_awaited_once()
        session.call_tool.return_value = CallToolResult(
            content=[], structuredContent={"errno": 0, "data": {"list": [], "has_more": 1}}
        )
        with self.assertRaisesRegex(ValueError, "空页"):
            await page_items(session, "file_list", {"dir": "/课程"})

    async def test_partial_rescan_keeps_previous_tree(self) -> None:
        tree = {"/课程/系列": [entry("/课程/系列/开头.mp4", "1", 1)]}
        with TemporaryDirectory() as output:
            root = Path(output).resolve()
            async with create_connected_server_and_client_session(build_server(root)) as client:
                with patch("baidu_course_mcp.server.walk_courses", side_effect=[tree, {}]):
                    scan = await client.call_tool("scan_course_tree", {"folder": "/课程"})
                    self.assertFalse(scan.isError)
                    index = root / "课程/课程树.json"
                    original = index.read_bytes()
                    retry = await client.call_tool("scan_course_tree", {"folder": "/课程"})
                    self.assertTrue(retry.isError)
                    self.assertEqual(index.read_bytes(), original)
