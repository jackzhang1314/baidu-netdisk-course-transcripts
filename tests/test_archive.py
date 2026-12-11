import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from baidu_course_mcp.archive import (
    archive_status,
    course_path,
    episodes_for,
    load_manifest,
    save_manifest,
    save_transcript,
)
from baidu_course_mcp.baidu import parse_credential
from baidu_course_mcp.capture import Capture
from baidu_course_mcp.progress import COURSE_REPORT, PROJECT_REPORT, refresh_progress


class ArchiveTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.folder = "/示例系列/示例课程"
        self.directory = course_path(self.root, self.folder)
        self.episodes = episodes_for(
            [
                {"fsid": 8, "filename": "10. 后一集.mp4"},
                {"fsid": 7, "filename": "2. 前一集.mp4"},
                {"fsid": 9, "filename": "2. 前一集.mov"},
            ]
        )
        save_manifest(self.directory, self.folder, self.episodes)

    def test_identity_order_and_collision(self) -> None:
        directory, episodes = load_manifest(self.root, self.folder)
        self.assertEqual(directory, self.directory)
        self.assertEqual([episode.fsid for episode in episodes], ["7", "9", "8"])
        self.assertEqual(len({episode.filename for episode in episodes}), 3)
        manifest = json.loads((directory / "课程清单.json").read_text())
        self.assertEqual(manifest["course"], self.folder)

    def test_save_retry_and_preserve_conflict(self) -> None:
        episode = self.episodes[0]
        self.assertEqual(archive_status(self.directory, episode), "missing")
        output = save_transcript(self.directory, episode, "第一段\r\n\r\n第二段。")
        self.assertEqual(archive_status(self.directory, episode), "saved")
        self.assertEqual(output, save_transcript(self.directory, episode, "第一段\n\n第二段。"))
        with self.assertRaisesRegex(ValueError, "内容不同"):
            save_transcript(self.directory, episode, "不同正文")
        self.assertIn("第一段\n\n第二段。", Path(output["file"]).read_text())

    def test_loopback_form_accepts_only_manifest_ids(self) -> None:
        capture = Capture(self.directory, self.episodes)
        self.addCleanup(capture.close)
        with urlopen(capture.url, timeout=3) as result:
            self.assertIn("等待保存", result.read().decode())
        for fsid, allowed in (("999", False), ("7", True)):
            req = Request(capture.url, data=urlencode({"fsid": fsid, "body": "本机测试"}).encode())
            if allowed:
                with urlopen(req, timeout=3) as result:
                    self.assertIn("已保存并核对 7", result.read().decode())
            else:
                with self.assertRaises(HTTPError) as failure:
                    urlopen(req, timeout=3)
                self.assertEqual(failure.exception.code, 400)

    def test_reuse_existing_folder_and_classify_legacy(self) -> None:
        directory = course_path(self.root, self.folder, "已有课程")
        save_manifest(directory, self.folder, self.episodes)
        episode = self.episodes[0]
        (directory / episode.filename).write_text(f"# {episode.title}\n\n原来的正文\n")
        self.assertEqual(load_manifest(self.root, self.folder, "已有课程")[0], directory)
        self.assertEqual(archive_status(directory, episode), "unverified")
        with self.assertRaises(ValueError):
            course_path(self.root, self.folder, "../越界")
        with self.assertRaises(ValueError):
            load_manifest(self.root, "/其他课程", "已有课程")

    def test_batch_keeps_success_and_reports_invalid_records(self) -> None:
        capture = Capture(self.directory, self.episodes)
        self.addCleanup(capture.close)
        data = [
            {"fsid": "7", "body": "原样保存"},
            {"fsid": "999", "body": "课程外的文件"},
            {"fsid": "8", "body": ""},
        ]
        req = Request(capture.batch_url, data=urlencode({"batch": json.dumps(data)}).encode())
        with urlopen(req, timeout=3) as reply:
            result = reply.read().decode()
            self.assertIn("已保存并核对 7", result)
            self.assertIn("未保存 999", result)
            self.assertIn("未保存 8", result)
        self.assertEqual(archive_status(self.directory, self.episodes[0]), "saved")
        self.assertEqual(archive_status(self.directory, self.episodes[-1]), "missing")

    def test_loopback_verifies_clipboard_body_before_writing(self) -> None:
        capture = Capture(self.directory, self.episodes)
        self.addCleanup(capture.close)
        head = "这是本节课程文稿开头的核对文字"
        anchor = "截断之前最后一句用来核对的文字"
        evidence = json.dumps({"head": head, "anchor": anchor, "truncated": True})
        for body in ("这是其他课程的正文和错误剪贴板" + anchor, head + "\n" + anchor):
            request = Request(
                capture.url, data=urlencode({"fsid": "7", "body": body, "witness": evidence}).encode()
            )
            with self.assertRaises(HTTPError) as failure:
                urlopen(request, timeout=3)
            self.assertEqual(failure.exception.code, 400)
            self.assertEqual(archive_status(self.directory, self.episodes[0]), "missing")
        body = head + "\n\n" + anchor + "\n\n课程结束。"
        request = Request(
            capture.url, data=urlencode({"fsid": "7", "body": body, "witness": evidence}).encode()
        )
        with urlopen(request, timeout=3) as reply:
            self.assertIn("已保存并核对 7", reply.read().decode())
        self.assertTrue((self.directory / self.episodes[0].filename).read_text().endswith(body + "\n"))

    def test_every_save_updates_progress_and_reports_can_be_rebuilt(self) -> None:
        overview = refresh_progress(self.root)
        report = self.directory / COURSE_REPORT
        self.assertIn("已保存 0 节，待处理 3 节", report.read_text())
        capture = Capture(self.directory, self.episodes, self.root)
        self.addCleanup(capture.close)
        for position, episode in enumerate(self.episodes[:2], start=1):
            request = Request(
                capture.url, data=urlencode({"fsid": episode.fsid, "body": "本节完整正文。"}).encode()
            )
            with urlopen(request, timeout=3) as reply:
                self.assertIn(f"已保存并核对 {episode.fsid}", reply.read().decode())
            counts = f"已保存 {position} 节，待处理 {3 - position} 节"
            self.assertIn(counts, report.read_text())
            self.assertIn(counts, overview.read_text())
        self.assertIn("下一项为 **10. 后一集**", report.read_text())
        report.unlink()
        overview.unlink()
        self.assertEqual(refresh_progress(self.root), self.root / PROJECT_REPORT)
        self.assertIn("已保存 2 节，待处理 1 节", report.read_text())

    def test_credential_url_restricts_provider(self) -> None:
        valid = "https://openapi.baidu.com/oauth/2.0/login_success#access_token=demo.123"
        self.assertEqual(parse_credential(valid), "demo.123")
        with self.assertRaises(ValueError):
            parse_credential(valid.replace("openapi.baidu.com", "example.com"))


if __name__ == "__main__":
    unittest.main()
