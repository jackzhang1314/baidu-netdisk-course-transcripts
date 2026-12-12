"""A one-course loopback form for transferring Computer Use text locally."""

import json
import secrets
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import parse_qs

from .archive import Episode, read_manifest, save_transcript
from .form import player_form, render_form
from .player import PlayerQueue
from .progress import CourseSnapshot, refresh_progress

MAX_REQUEST = 4_000_000
MAX_BATCH = 16


def verify_witness(body: str, witness: str) -> str | None:
    evidence = json.loads(witness)
    if not isinstance(evidence, dict):
        raise ValueError("核对信息必须是 JSON 对象。")
    fsid = evidence.get("fsid")
    if fsid is not None and (not isinstance(fsid, str) or not fsid.isdecimal()):
        raise ValueError("核对信息中的 fsid 须为数字字符串。")
    head, anchor, truncated = (
        evidence.get("head"),
        evidence.get("anchor"),
        evidence.get("truncated"),
    )
    if not isinstance(head, str) or not isinstance(anchor, str) or not isinstance(truncated, bool):
        raise ValueError("核对信息缺少开头、锚点或截断状态。")
    head, anchor, normalized = ("".join(text.split()) for text in (head, anchor, body))
    if not truncated and normalized and len(normalized) < 12 and head == anchor == normalized:
        return fsid
    if len(head) < 12 or len(anchor) < 12 or not normalized.startswith(head):
        raise ValueError("复制正文开头与当前课节不符。")
    position = normalized.rfind(anchor)
    if position < 0:
        raise ValueError("复制正文找不到快照末端，请核对当前课节。")
    if not truncated and not normalized.endswith(anchor):
        raise ValueError("文稿结尾不符，请核对是否复制了其他内容。")
    if truncated and position + len(anchor) >= len(normalized):
        raise ValueError("未验证复制正文越过截断点。")
    return fsid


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
        player_route = route + "/player"
        routes = (route, batch_route, player_route)
        index = {episode.fsid: episode for episode in episodes}

        snapshot = CourseSnapshot(directory)
        snapshot.inspect(episodes)
        self.lock = lock = Lock()
        self.player = player = PlayerQueue(root or directory, snapshot, episodes)
        manifest = directory / "课程清单.json"
        original_course = read_manifest(directory)[0] if manifest.is_file() else None
        self.course = original_course
        self.snapshot = snapshot
        self.episodes = episodes

        class Handler(BaseHTTPRequestHandler):
            timeout = 15

            def log_message(self, format: str, *args: object) -> None:
                pass

            def page(self, status: HTTPStatus, message: str, values: dict[str, str]) -> None:
                batch = self.path == batch_route
                content = render_form(
                    snapshot, batch, message, values, route if batch else batch_route
                )
                self.respond(status, content)

            def player_page(self, receipt: dict[str, object]) -> None:
                data = json.dumps({**player.plan(), "receipt": receipt},ensure_ascii=False)
                self.respond(HTTPStatus.OK, player_form(directory.name,data))

            def respond(self, status: HTTPStatus, content: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
                )
                self.end_headers()
                self.wfile.write(content)

            def do_GET(self) -> None:
                if self.path not in routes:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                with lock:
                    snapshot.inspect(episodes)
                    if self.path == player_route:
                        self.player_page({})
                    else:
                        self.page(HTTPStatus.OK, "等待保存", {})

            def do_POST(self) -> None:
                if self.path not in routes:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                fields: dict[str, str] = {}
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= MAX_REQUEST:
                        raise ValueError("请求大小无效，请拆分批次后重试。")
                    raw = self.rfile.read(size)
                    if len(raw) != size:
                        raise ValueError("提交中断，请重新粘贴完整文稿。")
                    parsed = parse_qs(raw.decode(), max_num_fields=4, errors="strict")
                    fields = {name: values[0] for name, values in parsed.items()}
                    with lock:
                        if original_course is not None and read_manifest(directory) != (
                            original_course,
                            episodes,
                        ):
                            raise ValueError("课程清单已变化，请重新打开保存页核对课节。")
                        if self.path == player_route:
                            self.player_page(player.event(fields["event"]))
                            return
                        if self.path == batch_route:
                            self.save_batch(fields["batch"])
                            return
                        fsid = fields.get("fsid", "").strip()
                        body = fields["body"]
                        if fields.get("witness", "").strip():
                            player_id = verify_witness(body, fields["witness"])
                            if player_id and fsid and fsid != player_id:
                                raise ValueError("核对信息与填写的文件 ID 不一致。")
                            fsid = player_id or fsid
                        if fsid not in index:
                            raise ValueError("文件 ID 不在本课程清单中，请核对播放器。")
                        message = self.save_episode(index[fsid], body)
                        self.page(HTTPStatus.OK, message + self.update_progress(), {})
                except KeyError:
                    self.page(HTTPStatus.BAD_REQUEST, "缺少网盘文件 ID 或文稿正文。", fields)
                except json.JSONDecodeError:
                    self.page(HTTPStatus.BAD_REQUEST, "JSON 格式有误，请检查引号和逗号。", fields)
                except ValueError as error:
                    self.page(HTTPStatus.BAD_REQUEST, str(error), fields)
                except OSError:
                    self.page(
                        HTTPStatus.INTERNAL_SERVER_ERROR, "本地文件保存失败，请检查目录。", fields
                    )

            def save_batch(self, payload: str) -> None:
                records = decode_batch(payload)
                messages = []
                failed = []
                for fsid, body in records:
                    try:
                        if fsid not in index:
                            raise ValueError("文件 ID 不在本课程清单")
                        receipt = self.save_episode(index[fsid], body)
                    except (OSError, ValueError) as error:
                        reason = str(error) if isinstance(error, ValueError) else "本地文件保存失败"
                        messages.append(f"未保存 {fsid}，{reason}")
                        failed.append({"fsid": fsid, "body": body})
                    else:
                        messages.append(receipt)
                if len(failed) < len(records):
                    messages[-1] += self.update_progress()
                values = {}
                if failed:
                    messages.append("输入框仅保留未保存项，请修正后重试。")
                    values["batch"] = json.dumps(failed, ensure_ascii=False)
                self.page(HTTPStatus.OK, "\n".join(messages), values)

            def save_episode(self, episode: Episode, body: str) -> str:
                saved = save_transcript(directory, episode, body)
                return f"已保存并核对 {episode.fsid}，{saved['characters']} 字符"

            def update_progress(self) -> str:
                if root is None:
                    snapshot.inspect(episodes)
                else:
                    try:
                        refresh_progress(root, [(directory, episodes)], snapshot=snapshot)
                    except (OSError, ValueError):
                        snapshot.inspect(episodes)
                        return "。进度文档暂未更新，可用 refresh_archive_progress 重建。"
                return ""

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}{route}"
        self.batch_url = self.url + "/batch"
        self.player_url = self.url + "/player"
        self.thread = Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
