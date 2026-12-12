import json
import re
import unittest
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from html import unescape
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode
from urllib.request import urlopen

from mcp import ClientSession
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import CallToolResult

from baidu_course_mcp.archive import Episode, save_manifest, save_transcript
from baidu_course_mcp.capture import Capture
from baidu_course_mcp.checkpoint import FILE, Attempt, observe, read_attempts
from baidu_course_mcp.preflight import Hint, digest, probe
from baidu_course_mcp.progress import COURSE_REPORT
from baidu_course_mcp.server import build_server


def event(plan: dict[str, Any], state: str = "blank", **extra: Any) -> str:
    e = plan["next"]
    return json.dumps(dict(fsid=e["fsid"], title=e["title"], state=state, seq=plan["seq"]) | extra)


def submit(url: str, data: str) -> dict[str, Any]:
    with urlopen(url, urlencode({"event": data}).encode(), timeout=3) as response:
        html = response.read().decode()
    match = re.search(r'<pre role="status">(.*?)</pre>', html)
    assert match
    result = json.loads(unescape(match[1]))
    assert isinstance(result, dict)
    return result


class PlayerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.directory = self.root / "课程"
        self.episodes = [Episode(str(i), f"课节{i}", f"{i}.md") for i in range(1, 4)]
        save_manifest(self.directory, "/课程", self.episodes)

    def capture(self) -> Capture:
        cap = Capture(self.directory, self.episodes, self.root)
        self.addCleanup(cap.close)
        cap.player.prepare(cap.snapshot.pending, {})
        return cap

    def test_restart_mid_blank_then_stale_deferred_once(self) -> None:
        cap = self.capture()
        q = cap.player
        for _ in range(2):
            q.event(event(q.plan()))
        cap.close()
        q = self.capture().player
        self.assertEqual(q.plan()["checks"], 2)
        for expected in ["refresh", "wait", "wait", "reopen", "wait", "wait", "deferred"]:
            result = q.event(event(q.plan(), "stale"))
            self.assertEqual(result["status"], expected)
        self.assertIn("文稿面板仍属其他课节", (self.directory / COURSE_REPORT).read_text())
        self.assertEqual(self.capture().player.plan()["next"]["fsid"], "2")
        self.assertFalse((self.directory / "1.md").exists())

    def test_reopen_ack_survives_restart_and_does_not_close_twice(self) -> None:
        q = self.capture().player
        for _ in range(3):
            q.event(event(q.plan(), "no_entry"))
        self.assertEqual(q.plan()["action"], "reopen")
        q.event(event(q.plan(), "closed"))
        resumed = self.capture().player
        self.assertEqual(resumed.plan()["action"], "locate")
        self.assertTrue(resumed.plan()["reopened"])
        with self.assertRaises(ValueError):
            resumed.event(event(resumed.plan(), "closed"))
        for _ in range(3):
            resumed.event(event(resumed.plan(), "no_entry"))
        self.assertEqual(resumed.plan()["deferred"], 1)
        self.assertEqual(resumed.plan()["next"]["fsid"], "2")

    def test_elapsed_budget_and_missing_entry(self) -> None:
        for reason in ("switch", "no_entry"):
            a = Attempt()
            for now in (10, 15, 16, 21):
                observe(a, reason, now)
            self.assertTrue(a.deferred and a.reopened and not a.refreshed)

    def test_replay_and_duplicate(self) -> None:
        cap = self.capture()
        q = cap.player
        q.prepare(self.episodes, {"1": Hint("课节1.mp4", "file_meta", digest("这是原文。"))})
        payload = event(q.plan(), "ready", panel="1", complete=True, body="这是原文。")
        first = submit(cap.player_url, payload)
        self.assertEqual((first["saved"], first["next"]["fsid"]), (1, "2"))
        self.assertTrue(first["receipt"]["mcp_text_match"])
        self.assertEqual(submit(cap.player_url, payload), first)
        with self.assertRaisesRegex(ValueError, "过期"):
            q.event(payload + " ")
        second = submit(
            cap.player_url, event(first, "ready", panel="2", complete=True, body="这是 原文。")
        )
        self.assertEqual(second["receipt"]["reason"], "duplicate")
        self.assertEqual(second["next"]["fsid"], "3")
        self.assertFalse((self.directory / "2.md").exists())

    def test_interrupted_after_write_and_out_of_order(self) -> None:
        q = self.capture().player
        plan = q.plan()
        for changes in ({"title": "错集"}, {"panel": "9"}, {"fsid": "2"}):
            with self.assertRaises(ValueError):
                q.event(
                    event(plan, "ready", complete=True, body="正文。", **({"panel": "1"} | changes))
                )
        save_transcript(self.directory, self.episodes[0], "正文。")
        receipt = q.event(event(plan, "ready", panel="1", complete=True, body="正文。"))
        self.assertEqual(receipt["status"], "already_saved")
        self.assertEqual(q.plan()["next"]["fsid"], "2")
        q.event(event(q.plan(), "ready", panel="2", complete=True, body="半句，"))
        self.assertEqual(q.plan()["deferred"], 1)
        self.assertFalse((self.directory / "2.md").exists())

    def test_invalid_checkpoint_preserved(self) -> None:
        path = self.directory / FILE
        path.write_text("invalid")
        with self.assertRaisesRegex(ValueError, "损坏"):
            read_attempts(self.directory)
        self.assertEqual(path.read_text(), "invalid")

    async def test_mcp_window_refill_and_selective_retry(self) -> None:
        save_transcript(self.directory, self.episodes[0], "已保存。")
        server = build_server(self.root)
        args = {"folder": "/课程", "limit": 1, "check_documents": False}
        async with create_connected_server_and_client_session(server) as client:
            try:
                with patch(
                    "baidu_course_mcp.server.probe",
                    return_value={"2": Hint("", "file_meta", mismatch=True)},
                ) as remote:
                    first = (await client.call_tool("resume_capture", args)).structuredContent
                    remote.assert_awaited_once_with("/课程", self.episodes[1:2])
                assert first
                self.assertEqual(
                    (first["action"], first["pending_ids"], first["deferred"]), ("refill", [], 1)
                )
                self.assertTrue(
                    (await client.call_tool("resume_capture", {**args, "retry_ids": ["1"]})).isError
                )
                args["check_remote"] = False
                second = (await client.call_tool("resume_capture", args)).structuredContent
                assert second
                self.assertEqual(second["next"]["fsid"], "3")
                third = (
                    await client.call_tool("resume_capture", {**args, "retry_ids": ["2"]})
                ).structuredContent
                assert third
                self.assertEqual(third["next"]["fsid"], "2")
                self.assertEqual(third["deferred"], 0)
            finally:
                await client.call_tool("stop_capture", {})

    async def test_meta_unordered_missing_fallback_stops_early(self) -> None:
        def row(i: int) -> dict[str, Any]:
            return dict(
                fsid=i,
                filename=f"课节{i}.mp4",
                category=1,
                path=f"/课程/课节{i}.mp4",
                abstract="摘要",
            )

        def response(rows: list[dict[str, Any]]) -> CallToolResult:
            return CallToolResult(
                content=[], structuredContent={"errno": 0, "data": {"list": rows, "has_more": 1}}
            )

        session = AsyncMock(spec=ClientSession)
        session.call_tool.side_effect = [
            response([row(3) | {"path": "/其他/课节3.mp4"}, row(1)]),
            response([row(2)]),
        ]

        @asynccontextmanager
        async def fake(timeout: int) -> AsyncIterator[ClientSession]:
            yield session

        with patch("baidu_course_mcp.preflight.upstream", fake):
            hints = await probe("/课程", self.episodes)
        self.assertEqual(session.call_tool.await_count, 2)
        self.assertEqual(hints["1"].digest, "")
        self.assertTrue(hints["3"].mismatch)
        self.assertEqual(hints["2"].source, "file_video_list")

    async def test_remote_failure_keeps_local_queue(self) -> None:
        with patch("baidu_course_mcp.preflight.upstream", side_effect=ValueError("offline")):
            self.assertEqual(await probe("/课程", self.episodes), {})
