import asyncio
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from mcp.shared.memory import create_connected_server_and_client_session

from baidu_course_mcp.archive import Episode, read_manifest, save_manifest, save_transcript
from baidu_course_mcp.batch import prepare_batch, read_batch
from baidu_course_mcp.capture import Capture, verify_witness
from baidu_course_mcp.progress import COURSE_REPORT, CourseSnapshot, refresh_progress
from baidu_course_mcp.server import build_server


def post(url: str, **fields: str) -> str:
    with urlopen(url, urlencode(fields).encode(), timeout=3) as response:
        body: bytes = response.read()
        return body.decode()


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.directory = self.root / "课程"
        self.episodes = [Episode(str(i), f"课节{i}", f"{i}.md") for i in range(4)]
        save_manifest(self.directory, "/课程", self.episodes)

    def capture(self) -> Capture:
        cap = Capture(self.directory, self.episodes, self.root)
        self.addCleanup(cap.close)
        return cap

    def test_batch_one_refresh_and_failed_rows_retained(self) -> None:
        cap = self.capture()
        batch = [{"fsid": str(i), "body": f"第{i}集文稿"} for i in (1, 2, 9)]
        with patch("baidu_course_mcp.capture.refresh_progress", wraps=refresh_progress) as refresh:
            result = post(cap.batch_url, batch=json.dumps(batch))
            refresh.assert_called_once()
        self.assertIn("已保存 2/4", result)
        self.assertIn("第9集文稿", result)
        self.assertNotIn("第1集文稿", result)
        self.assertIn("已保存 2 节", (self.directory / COURSE_REPORT).read_text())

    def test_witness_id_and_failed_form_preserve_text(self) -> None:
        cap = self.capture()
        body = "本节短稿"
        proof = json.dumps(dict(fsid="0", head=body, anchor=body, truncated=False))
        with self.assertRaises(HTTPError) as failure:
            post(cap.url, fsid="1", body=body, witness=proof)
        with failure.exception as response:
            html = response.read().decode()
            self.assertIn("不一致", html)
            self.assertIn(body, html)
        self.assertFalse((self.directory / "1.md").exists())
        result = post(cap.url, body=body, witness=proof)
        self.assertIn("已保存并核对 0", result)
        self.assertIn("课节1", result)
        long = "这是一段用于验证完整结尾的示例文稿"
        with self.assertRaisesRegex(ValueError, "结尾"):
            verify_witness(
                long + "意外尾巴", json.dumps(dict(head=long, anchor=long, truncated=False))
            )

    def test_snapshot_invalidates_edits_and_deletions(self) -> None:
        episode = self.episodes[0]
        save_transcript(self.directory, episode, "原稿")
        state = CourseSnapshot(self.directory)
        state.inspect(self.episodes)
        self.assertEqual(state.saved, 1)
        with patch("baidu_course_mcp.progress.episode_status") as check:
            state.inspect(self.episodes)
            check.assert_not_called()
        path = self.directory / episode.filename
        path.write_text("冲突")
        state.inspect(self.episodes)
        self.assertEqual((state.saved, state.review), (0, 1))
        path.unlink()
        state.inspect(self.episodes)
        self.assertEqual(len(state.pending), 4)

    def test_stale_form_and_shrunken_scan(self) -> None:
        cap = self.capture()
        with self.assertRaisesRegex(ValueError, "缺少"):
            save_manifest(self.directory, "/课程", self.episodes[:2])
        self.assertEqual(read_manifest(self.directory)[1], self.episodes)
        save_manifest(self.directory, "/课程", self.episodes + [Episode("5", "新增", "5.md")])
        with self.assertRaises(HTTPError) as failure:
            post(cap.url, fsid="0", body="旧页面")
        failure.exception.close()
        self.assertFalse((self.directory / "0.md").exists())

    def test_report_conflict_does_not_lose_receipt(self) -> None:
        report = self.directory / COURSE_REPORT
        report.write_text("个人笔记")
        result = post(self.capture().url, fsid="0", body="正文")
        self.assertIn("已保存并核对 0", result)
        self.assertIn("暂未更新", result)
        self.assertEqual(report.read_text(), "个人笔记")
        self.assertTrue((self.directory / "0.md").is_file())

    async def test_session_reuse_next_and_review(self) -> None:
        (self.directory / "0.md").write_text("冲突")
        save_transcript(self.directory, self.episodes[1], "已归档")
        args = {"folder": "/课程"}
        async with create_connected_server_and_client_session(build_server(self.root)) as client:
            try:
                first = (await client.call_tool("start_capture", args)).structuredContent
                second = (await client.call_tool("start_capture", args)).structuredContent
                assert first and second
                self.assertEqual(first["url"], second["url"])
                self.assertEqual(first["next"]["fsid"], "2")
                self.assertIn("下一项为 **课节2**", (self.directory / COURSE_REPORT).read_text())
                status = await client.call_tool("course_status", {**args, "pending_limit": 1})
                info = status.structuredContent
                assert info
                self.assertEqual(
                    (info["missing"], info["review"], len(info["episodes"])), (2, 1, 1)
                )
            finally:
                await client.call_tool("stop_capture", {})

    async def test_cancel_persists_completed_names_and_resume_by_id(self) -> None:
        started = asyncio.Event()
        calls: list[str] = []

        async def lookup(names: list[str], within: str) -> list[dict[str, Any]]:
            name = names[0]
            calls.append(name)
            if name == "乙":
                return [dict(query=name, status="resolved", path="/乙")]
            if len(calls) == 4:
                started.set()
            await asyncio.Event().wait()
            raise AssertionError

        names = list("甲乙丙丁戊")
        with patch("baidu_course_mcp.batch.search_folders", lookup):
            task = asyncio.create_task(prepare_batch(self.root, names, "/", 5, False))
            await asyncio.wait_for(started.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(len(calls), 4)
        batch_id = next((self.root / "批量任务").glob("*.json")).stem
        saved = read_batch(self.root, batch_id)["requests"]
        self.assertEqual([item["query"] for item in saved if item["status"] == "resolved"], ["乙"])
        calls.clear()

        async def missing(names: list[str], within: str) -> list[dict[str, Any]]:
            calls.extend(names)
            return [dict(query=names[0], status="missing", path=None)]

        with patch("baidu_course_mcp.batch.search_folders", missing):
            async with create_connected_server_and_client_session(
                build_server(self.root)
            ) as client:
                for limit in (4, 2, 2):
                    reply = await client.call_tool(
                        "resume_course_batch",
                        dict(
                            batch_id=batch_id,
                            limit=limit,
                            retry_unresolved=True,
                        ),
                    )
                    data = reply.structuredContent
                    assert data
                    self.assertEqual((data["pending"], data["resolved"]), (0, 1))
                    self.assertEqual(len(data["changed"]), limit)
        self.assertEqual(calls, list("甲丙丁戊") * 2)
