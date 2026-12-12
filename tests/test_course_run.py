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

from baidu_course_mcp.archive import (
    Episode,
    episodes_for,
    read_manifest,
    save_manifest,
    save_transcript,
)
from baidu_course_mcp.audit import audit
from baidu_course_mcp.player import log_event
from baidu_course_mcp.preflight import probe
from baidu_course_mcp.queue import queue_status
from baidu_course_mcp.server import build_server


def rows(n: int) -> list[dict[str, Any]]:
    return [
        dict(fsid=i, filename=f"{i}.mp4", path=f"/A/{i}.mp4", category=1, md5="x" * 32)
        for i in range(1, n + 1)
    ]


class CourseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.dir = self.root / "A"

    async def test_sync_and_incremental_resume(self) -> None:
        args = {"folder": "/A", "sync": True, "limit": 100}
        async with create_connected_server_and_client_session(build_server(self.root)) as client:
            try:
                with (
                    patch("baidu_course_mcp.server.inventory", side_effect=[rows(99), rows(100)]),
                    patch("baidu_course_mcp.server.probe") as extra,
                ):
                    first = (await client.call_tool("resume_capture", args)).structuredContent
                    assert first
                    self.assertEqual((first["added"], first["remote"]["verified"]), (99, 99))
                    for e in read_manifest(self.dir)[1]:
                        save_transcript(self.dir, e, e.title + "。")
                    second = (await client.call_tool("resume_capture", args)).structuredContent
                    assert second
                    self.assertEqual(
                        (second["added"], second["saved"], second["pending_ids"]), (1, 99, ["100"])
                    )
                    extra.assert_not_called()
                with patch(
                    "baidu_course_mcp.server.inventory",
                    return_value=[rows(1)[0] | {"path": "/B/1.mp4"}],
                ):
                    self.assertTrue((await client.call_tool("resume_capture", args)).isError)
                self.assertEqual(len(read_manifest(self.dir)[1]), 100)
            finally:
                await client.call_tool("stop_capture", {})

    async def test_meta_chunk_limit(self) -> None:
        client = AsyncMock(spec=ClientSession)
        client.call_tool.side_effect = [
            CallToolResult(content=[], structuredContent={"errno": 0, "data": {"list": part}})
            for part in (rows(10), rows(15)[10:])
        ]

        @asynccontextmanager
        async def fake(timeout: int) -> AsyncIterator[ClientSession]:
            yield client

        with patch("baidu_course_mcp.preflight.upstream", fake):
            found = await probe("/A", episodes_for(rows(15)))
        self.assertEqual(len(found), 15)
        self.assertEqual(
            [len(c.args[1]["fsids"]) for c in client.call_tool.await_args_list], [10, 5]
        )

    def test_preserve_changed_video(self) -> None:
        old = episodes_for(rows(1))
        save_manifest(self.dir, "/A", old)
        with self.assertRaises(ValueError):
            save_manifest(self.dir, "/A", episodes_for([rows(1)[0] | {"md5": "y" * 32}]))
        self.assertEqual(read_manifest(self.dir)[1], old)
        self.assertNotIn("md5", json.loads((self.dir / "课程清单.json").read_text())["episodes"][0])

    def test_queue_resume_reconciles_disk(self) -> None:
        items = [{"folder": "/A"}, {"folder": "/B"}]
        es = episodes_for(rows(1))
        for name in ("A", "B"):
            save_manifest(self.root / name, "/" + name, es)
        result = queue_status(self.root, items, None)
        self.assertEqual(result["next"], items[0])
        save_transcript(self.dir, es[0], "正文。")
        self.assertEqual(queue_status(self.root, None, result["queue_id"])["next"], items[1])
        (self.root / "B" / "1.md").write_text("冲突")
        done = queue_status(self.root, None, result["queue_id"])
        self.assertIsNone(done["next"])
        self.assertFalse(done["complete"])
        with self.assertRaises(ValueError):
            queue_status(self.root, items * 2, None)

    def test_quality_is_advisory(self) -> None:
        es = [Episode(str(i), str(i), str(i) + ".md") for i in range(6)]
        save_manifest(self.dir, "/A", es)
        for i, e in enumerate(es):
            body = "".join(str(n) for n in range(500 * i, 500 * (i + 1))) + "。"
            if i == 5:
                body = "过短。"
            save_transcript(self.dir, e, body)
            log_event(
                self.dir,
                {"fsid": e.fsid, "status": "saved", "duration_s": 300, "characters": len(body)},
                None,
            )
        result = audit(self.dir, es)
        self.assertEqual(result["saved"], 6)
        self.assertEqual(result["flagged"][0]["fsid"], "5")
        self.assertEqual(len(result["flagged"][0]["checks"]), 2)
        self.assertEqual(audit(self.dir, es), result)

    def test_local_wait_credit_ends_at_refresh_boundary(self) -> None:
        from baidu_course_mcp.checkpoint import Attempt, observe

        attempt = Attempt()
        observe(attempt, "blank", 30, 5000)
        self.assertEqual(attempt.action, "refresh")
        observe(attempt, "blank", 31, -1000)
        self.assertEqual((attempt.action, attempt.since), ("wait", 31))
        observe(attempt, "blank", 36)
        self.assertEqual(attempt.action, "reopen")
        self.assertFalse(attempt.deferred)
        observe(attempt, "blank", 40, 30000)
        self.assertTrue(attempt.deferred)
        self.assertEqual(attempt.since, 35)

    def test_timing_and_overlap_read_only(self) -> None:
        es = episodes_for(rows(2))
        save_manifest(self.dir, "/A", es)
        content = "".join(str(i) for i in range(600))
        for n, ep in enumerate(es):
            body = content + str(n) + "。"
            save_transcript(self.dir, ep, body)
            receipt = {"fsid": ep.fsid, "status": "saved", "characters": len(body)}
            log_event(self.dir, receipt, {"steps": 1, "elapsed_ms": 100, "calls": 1})
            log_event(self.dir, receipt, {"steps": 3, "elapsed_ms": (n + 1) * 500, "calls": 8})
        result = audit(self.dir, es)
        self.assertEqual(result["steps"], 6)
        self.assertEqual(result["timing"]["native_calls"], 16)
        self.assertEqual(result["timing"]["median_before_submit_ms"], 750)
        self.assertEqual(len(result["flagged"]), 1)
        self.assertIn("疑似近似", result["flagged"][0]["checks"][0])
        self.assertEqual(result["saved"], 2)

    async def test_queue_advances_only_within_requested_budget(self) -> None:
        from baidu_course_mcp.preflight import Hint

        items = [{"folder": "/" + name} for name in "ABC"]
        for number, name in enumerate("ABC", 1):
            save_manifest(self.root / name, "/" + name, [Episode(str(number), name, name + ".md")])
        async with create_connected_server_and_client_session(build_server(self.root)) as client:
            try:
                with (
                    patch("baidu_course_mcp.server.discover", return_value=[]),
                    patch(
                        "baidu_course_mcp.server.probe",
                        side_effect=[
                            {"1": Hint("", "file_meta", mismatch=True)},
                            {"2": Hint("", "file_meta", mismatch=True)},
                            {"3": Hint("C.mp4", "file_meta")},
                        ],
                    ) as probe_mock,
                ):
                    first = (
                        await client.call_tool(
                            "capture_queue", {"courses": items, "limit": 1, "start": True}
                        )
                    ).structuredContent
                    assert first
                    self.assertTrue(first["refill"])
                    self.assertNotIn("job", first)
                    self.assertEqual(probe_mock.await_count, 1)
                    second = (
                        await client.call_tool(
                            "capture_queue",
                            {"queue_id": first["queue_id"], "limit": 2, "start": True},
                        )
                    ).structuredContent
                    assert second
                    self.assertFalse(second["refill"])
                    self.assertEqual(second["job"]["folder"], "/C")
                    self.assertEqual(second["deferred"], 2)
                    self.assertEqual(second["remaining"], 1)
                    self.assertFalse(second["complete"])
            finally:
                await client.call_tool("stop_capture", {})
