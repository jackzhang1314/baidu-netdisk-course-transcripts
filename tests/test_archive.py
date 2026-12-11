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

    def test_credential_url_restricts_provider(self) -> None:
        valid = "https://openapi.baidu.com/oauth/2.0/login_success#access_token=demo.123"
        self.assertEqual(parse_credential(valid), "demo.123")
        with self.assertRaises(ValueError):
            parse_credential(valid.replace("openapi.baidu.com", "example.com"))


if __name__ == "__main__":
    unittest.main()
