"""A one-course loopback form for transferring Computer Use text locally."""

import html
import secrets
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs

from .archive import Episode, save_transcript

MAX_REQUEST = 4_000_000


class Capture:
    def __init__(self, directory: Path, episodes: list[Episode]) -> None:
        route = "/" + secrets.token_urlsafe(24)
        index = {episode.fsid: episode for episode in episodes}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def page(self, status: HTTPStatus, message: str) -> None:
                content = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>本地课程文稿保存</title><h1>本地课程文稿保存</h1>
<p id="result">{html.escape(message)}</p><form method="post" autocomplete="off">
<p><label>网盘文件 ID <input name="fsid" required></label></p>
<p><label>文稿正文 <textarea name="body" required rows="12" cols="80"></textarea></label></p>
<button>保存并核对</button></form></html>""".encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Security-Policy", "default-src 'none'; form-action 'self'"
                )
                self.end_headers()
                self.wfile.write(content)

            def do_GET(self) -> None:
                if self.path == route:
                    self.page(HTTPStatus.OK, "等待保存")
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)

            def do_POST(self) -> None:
                if self.path != route:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= MAX_REQUEST:
                        raise ValueError("请求大小无效。")
                    fields = parse_qs(self.rfile.read(size).decode("utf-8"), max_num_fields=4)
                    fsid = fields["fsid"][0]
                    if fsid not in index:
                        raise ValueError("文件 ID 不在本课程清单中。")
                    saved = save_transcript(directory, index[fsid], fields["body"][0])
                    self.page(HTTPStatus.OK, f"已保存并核对 {fsid}，{saved['characters']} 字符")
                except KeyError:
                    self.page(HTTPStatus.BAD_REQUEST, "缺少网盘文件 ID 或文稿正文。")
                except ValueError as error:
                    self.page(HTTPStatus.BAD_REQUEST, str(error))
                except OSError:
                    self.page(HTTPStatus.INTERNAL_SERVER_ERROR, "本地文件保存失败。")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}{route}"
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
