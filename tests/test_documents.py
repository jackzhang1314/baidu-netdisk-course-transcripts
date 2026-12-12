import json
import unittest
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import AsyncMock, patch

from mcp import ClientSession
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import CallToolResult

from baidu_course_mcp.archive import Episode, archive_status, save_manifest, verified_body
from baidu_course_mcp.documents import candidates, capture_docs, extract
from baidu_course_mcp.player import log_event
from baidu_course_mcp.preflight import Hint, digest
from baidu_course_mcp.server import build_server


def reply(**data: Any) -> CallToolResult:
    return CallToolResult(content=[], structuredContent={"errno": 0, "data": data})


class DocumentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.directory = self.root / "课程"
        self.episode = Episode("1", "第1课", "1.md")
        self.episodes = [self.episode]
        save_manifest(self.directory, "/课程", self.episodes)
        self.hints = {"1": Hint("第1课.mp4", "file_meta")}
        self.doc = dict(
            fsid=2, filename="第1课.doc", path="/课程/第1课.doc", category=4, size=200, md5="a"
        )
        video = dict(fsid=1, filename="第1课.mp4", path="/课程/第1课.mp4", category=1, md5="b")
        self.meta = reply(list=[self.doc, video])
        text = "第1课\n原 文。"
        self.content = dict(
            fsid=2,
            name="第1课.doc",
            content=text,
            err_code=0,
            truncated=False,
            char_count=len(text),
        )

    def test_ambiguous_and_unsafe_candidates(self) -> None:
        for rows in (
            [self.doc, self.doc | {"fsid": 3}],
            [self.doc | {"path": "/其他/第1课.doc"}],
            [self.doc | {"size": 101 * 1024**2}],
            [self.doc | {"category": 1}],
        ):
            self.assertFalse(candidates("/课程", self.episodes, self.hints, rows))
        self.assertFalse(candidates("/课程", self.episodes, {}, [self.doc]))

    def test_partial_content_is_never_accepted(self) -> None:
        for change in (
            {"truncated": True},
            {"url": "temporary"},
            {"err_code": 40104},
            {"char_count": 1},
            {"name": "其他.doc"},
            {"content": ""},
        ):
            self.assertFalse(extract(self.content | change, self.episode, "第1课.doc"))

    async def test_preview_then_verified_capture_reuses_task_and_resumes(self) -> None:
        session = AsyncMock(spec=ClientSession)
        result = reply(taskid="task", status="succeeded", files=[self.content])
        session.call_tool.side_effect = [
            self.meta,
            reply(taskid="task"),
            result,
            self.meta,
            result,
            self.meta,
            result,
        ]

        @asynccontextmanager
        async def fake(timeout: int) -> AsyncIterator[ClientSession]:
            yield session

        async def read(expected: dict[str, str]) -> dict[str, Any]:
            return await capture_docs(
                self.root, self.directory, "/课程", self.episodes, {"1": "2"}, expected
            )

        with patch("baidu_course_mcp.documents.upstream", fake):
            self.assertEqual((await read({}))["files"][0]["status"], "needs_proof")
            self.assertEqual((await read({"1": digest("其他。")}))["saved"], 0)
            self.assertFalse((self.directory / "1.md").exists())
            self.assertEqual((await read({"1": digest("原文。")}))["saved"], 1)
            with self.assertRaises(ValueError):
                await read({})
        self.assertEqual(session.call_tool.await_count, 7)
        self.assertEqual(archive_status(self.directory, self.episode), "saved")
        raw = (self.directory / "1.md").read_text()
        self.assertIn("独立文稿", raw)
        self.assertEqual(verified_body(self.episode, raw), "原 文。")
        self.assertFalse(verified_body(Episode("3", "第1课", "1.md"), raw))

    async def test_discovery_failure_keeps_player_and_success_is_cached(self) -> None:
        async with create_connected_server_and_client_session(build_server(self.root)) as client:
            try:
                with (
                    patch("baidu_course_mcp.server.probe", return_value=self.hints),
                    patch(
                        "baidu_course_mcp.server.discover",
                        side_effect=[ValueError("offline"), [self.doc]],
                    ) as lookup,
                ):
                    for state in ("unavailable", "ok", "ok"):
                        plan = (
                            await client.call_tool("resume_capture", {"folder": "/课程"})
                        ).structuredContent
                        assert plan
                        self.assertEqual(plan["document_check"], state)
                        self.assertEqual(plan["next"]["fsid"], "1")
                        self.assertEqual(len(plan["documents"]), int(state == "ok"))
                    self.assertEqual(lookup.await_count, 2)
            finally:
                await client.call_tool("stop_capture", {})

    def test_metrics_exclude_text_and_do_not_break_saving(self) -> None:
        receipt: dict[str, Any] = {"fsid": "1", "status": "saved", "seq": "private"}
        log_event(self.directory, receipt, {"steps": 2, "body": "private", "calls": -1})
        path = self.directory / ".baidu-timing.jsonl"
        row = json.loads(path.read_text())
        self.assertEqual(row.keys(), {"fsid", "status", "timestamp_ms", "steps"})
        with patch("baidu_course_mcp.player.os.open", side_effect=OSError("full")):
            log_event(self.directory, receipt, None)
        self.assertIn("timing_warning", receipt)
