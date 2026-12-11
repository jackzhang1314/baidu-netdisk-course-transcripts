"""A one-course loopback form for transferring Computer Use text locally."""

import html
import json
import secrets
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs

from .archive import Episode, save_transcript
from .progress import refresh_progress

MAX_REQUEST = 4_000_000
MAX_BATCH = 16


def verify_witness(body: str, witness: str) -> None:
    evidence = json.loads(witness)
    if not isinstance(evidence, dict):
        raise ValueError("核对信息必须是 JSON 对象。")
    head, anchor, truncated = (
        evidence.get("head"),
        evidence.get("anchor"),
        evidence.get("truncated"),
    )
    if not isinstance(head, str) or not isinstance(anchor, str) or not isinstance(truncated, bool):
        raise ValueError("核对信息缺少开头、锚点或截断状态。")
    head, anchor, normalized = ("".join(text.split()) for text in (head, anchor, body))
    if len(head) < 12 or len(anchor) < 12 or not normalized.startswith(head):
        raise ValueError("复制正文开头与当前课节不符。")
    position = normalized.rfind(anchor)
    if position < 0 or (truncated and position + len(anchor) >= len(normalized)):
        raise ValueError("未验证复制正文越过截断点。")


def decode_batch(payload: str) -> list[tuple[str, str]]:
    data = json.loads(payload)
    if not isinstance(data, list) or not 1 <= len(data) <= MAX_BATCH:
        raise ValueError(f"批量输入须为 1 至 {MAX_BATCH} 条记录的 JSON 列表。")
    records = []
    seen: set[str] = set()
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("批量记录缺少网盘文件 ID 或文稿正文。")
        fsid, body = item.get("fsid"), item.get("body")
        if not isinstance(fsid, str) or not fsid.isdecimal() or not isinstance(body, str):
            raise ValueError("fsid 须为数字字符串，body 须为文稿文本。")
        if fsid in seen:
            raise ValueError("同一批次存在重复文件 ID。")
        seen.add(fsid)
        records.append((fsid, body))
    return records


class Capture:
    def __init__(self, directory: Path, episodes: list[Episode], root: Path | None = None) -> None:
        route = "/" + secrets.token_urlsafe(24)
        batch_route = route + "/batch"
        index = {episode.fsid: episode for episode in episodes}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def page(self, status: HTTPStatus, message: str) -> None:
                if self.path == batch_route:
                    fields = """<label>文稿批次 JSON
<textarea name="batch" required rows="12" cols="80"></textarea></label>"""
                else:
                    fields = """<p><label>网盘文件 ID <input name="fsid" required></label></p>
<p><label>文稿正文 <textarea name="body" required rows="12" cols="80"></textarea></label></p>
<p><label>文稿核对 JSON（可选） <input name="witness"></label></p>"""
                content = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>本地课程文稿保存</title><h1>本地课程文稿保存</h1>
<pre id="result">{html.escape(message)}</pre><form method="post" autocomplete="off">
{fields}<button>保存并核对</button></form></html>""".encode("utf-8")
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
                if self.path in (route, batch_route):
                    self.page(HTTPStatus.OK, "等待保存")
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)

            def do_POST(self) -> None:
                if self.path not in (route, batch_route):
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= MAX_REQUEST:
                        raise ValueError("请求大小无效。")
                    fields = parse_qs(self.rfile.read(size).decode("utf-8"), max_num_fields=4)
                    if self.path == batch_route:
                        self.save_batch(fields["batch"][0])
                        return
                    fsid = fields["fsid"][0]
                    if fsid not in index:
                        raise ValueError("文件 ID 不在本课程清单中。")
                    body = fields["body"][0]
                    if "witness" in fields:
                        verify_witness(body, fields["witness"][0])
                    self.page(HTTPStatus.OK, self.save_episode(index[fsid], body))
                except KeyError:
                    self.page(HTTPStatus.BAD_REQUEST, "缺少网盘文件 ID 或文稿正文。")
                except ValueError as error:
                    self.page(HTTPStatus.BAD_REQUEST, str(error))
                except OSError:
                    self.page(HTTPStatus.INTERNAL_SERVER_ERROR, "本地文件保存失败。")

            def save_batch(self, payload: str) -> None:
                try:
                    records = decode_batch(payload)
                except json.JSONDecodeError:
                    raise ValueError("批量输入不是有效的 JSON。") from None
                messages = []
                for fsid, body in records:
                    episode = index.get(fsid)
                    if episode is None:
                        messages.append(f"未保存 {fsid}，文件 ID 不在本课程清单")
                        continue
                    try:
                        message = self.save_episode(episode, body)
                    except ValueError as error:
                        messages.append(f"未保存 {fsid}，{error}")
                    except (OSError, UnicodeError):
                        messages.append(f"未保存 {fsid}，本地文件保存失败")
                    else:
                        messages.append(message)
                self.page(HTTPStatus.OK, "\n".join(messages))

            def save_episode(self, episode: Episode, body: str) -> str:
                saved = save_transcript(directory, episode, body)
                receipt = f"已保存并核对 {episode.fsid}，{saved['characters']} 字符"
                if root is not None:
                    try:
                        refresh_progress(root, [(directory, episodes)])
                    except (OSError, ValueError):
                        return receipt + "。进度文档暂未更新，可按本地清单重建。"
                return receipt

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}{route}"
        self.batch_url = self.url + "/batch"
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
