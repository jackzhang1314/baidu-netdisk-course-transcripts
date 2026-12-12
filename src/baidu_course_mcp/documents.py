"""Read independent transcript documents. A matching filename alone never authorizes a save."""

import asyncio
import json
import time
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, unquote

from .archive import Episode, atomic_write, read_manifest, save_transcript
from .baidu import page_items, response_object, upstream
from .checkpoint import journal
from .player import PlayerQueue
from .preflight import Hint, digest, hints_for
from .progress import CourseSnapshot, refresh_progress

Row = dict[str, Any]


def candidates(
    folder: str, episodes: list[Episode], hints: dict[str, Hint], rows: list[Row]
) -> list[Row]:
    result: list[Row] = []
    for e in episodes:
        hint = hints.get(e.fsid)
        if not hint or hint.mismatch:
            continue
        matches = []
        for row in rows:
            name = row.get("filename")
            path = row.get("path")
            key = str(row.get("fsid"))
            if (
                not isinstance(name, str)
                or not isinstance(path, str)
                or not key.isdecimal()
                or PurePosixPath(name).name != name
                or PurePosixPath(name).stem != e.title
                or PurePosixPath(name).suffix.lower() not in {".doc", ".docx", ".pdf"}
                or str(row.get("category")) != "4"
                or type(row.get("size")) is not int
                or not 0 < row["size"] <= 100 * 1024**2
                or key == e.fsid
                or str(PurePosixPath(folder) / name) not in (path, unquote(path))
            ):
                continue
            matches.append({"fsid": e.fsid, "document_id": key, "filename": name})
        if len(matches) == 1:
            result.extend(matches)
    return result


async def discover(folder: str) -> list[Row]:
    async with upstream(timeout=8) as client:
        return await page_items(client, "file_doc_list", {"dir": quote(folder, safe="")})


def extract(row: Row, e: Episode, name: str) -> str:
    text = row.get("content")
    if (
        row.get("err_code") != 0
        or row.get("truncated") is not False
        or row.get("name") != name
        or not isinstance(text, str)
        or not text.strip()
        or row.get("url")
        or row.get("char_count") != len(text)
        or "\x00" in text
    ):
        return ""
    first, sep, rest = text.strip().partition("\n")
    return rest.strip() if sep and digest(first) == digest(e.title) else text.strip()


async def capture_docs(
    root: Path,
    directory: Path,
    folder: str,
    episodes: list[Episode],
    documents: dict[str, str],
    expected: dict[str, str],
) -> Row:
    started = time.monotonic()
    if (
        not 1 <= len(documents) <= 5
        or len(set(documents.values())) != len(documents)
        or not set(expected) <= documents.keys()
        or any(not k.isdecimal() or not v.isdecimal() for k, v in documents.items())
    ):
        raise ValueError("每次传入 1 至 5 对不同的视频与文档 ID。")
    snapshot = CourseSnapshot(directory)
    snapshot.inspect(episodes)
    selected = [e for e in snapshot.pending if e.fsid in documents]
    if len(selected) != len(documents) or any(
        sum(x.title == e.title for x in episodes) != 1 for e in selected
    ):
        raise ValueError("只能读取当前清单中标题唯一的待处理课节。")
    async with upstream(timeout=25) as client:
        keys = [*documents, *documents.values()]
        response = await client.call_tool("file_meta", {"fsids": list(map(int, keys))})
        meta = response_object(response).get("data", {})
        rows = meta.get("list", [])
        hints = hints_for(folder, selected, rows, "file_meta")
        confirmed = candidates(folder, selected, hints, rows)
        if {x["fsid"]: x["document_id"] for x in confirmed} != documents:
            raise ValueError("网盘文件身份有变化，请重新核对。")
        names = {x["fsid"]: x["filename"] for x in confirmed}
        versions = {str(x["fsid"]): x.get("md5") for x in rows}
        if any(not versions.get(key) for key in keys):
            raise ValueError("缺少文件版本信息。")
        stamp = digest(json.dumps([documents, versions], sort_keys=True))
        task_file = directory / f".baidu-doc-{stamp}.json"
        if task_file.is_symlink():
            raise ValueError("文档任务记录异常。")
        if task_file.exists():
            task = json.loads(task_file.read_text())["taskid"]
        else:
            response = await client.call_tool(
                "file_content_create", {"fsids": [int(documents[e.fsid]) for e in selected]}
            )
            task = response_object(response)["data"]["taskid"]
            if not isinstance(task, str) or not task:
                raise ValueError("缺少百度文档任务编号。")
            atomic_write(task_file, json.dumps({"taskid": task}))
        for delay in (0, 0.6, 1.2, 2.4):
            if delay:
                await asyncio.sleep(delay)
            response = await client.call_tool("file_content_get", {"taskid": task})
            data = response_object(response)["data"]
            if data.get("taskid") != task:
                raise ValueError("任务编号不匹配。")
            if data.get("status") != "running":
                break
    if data.get("status") not in ("succeeded", "partial"):
        return {"status": data.get("status"), "saved": 0}
    result = []
    queue = PlayerQueue(root, snapshot, episodes)
    with journal(directory) as items:
        if read_manifest(directory) != (folder, episodes):
            raise ValueError("清单已更改，请重新对账。")
        for e in selected:
            key = e.fsid
            doc = documents[key]
            matches = [x for x in data["files"] if str(x.get("fsid")) == doc]
            body = extract(matches[0], e, names[key]) if len(matches) == 1 else ""
            item: Row = {"fsid": key, "document_id": doc, "status": "use_player"}
            snapshot.inspect(episodes)
            if body and e in snapshot.pending:
                fingerprint = digest(body)
                item.update(characters=len(body), sha256=fingerprint)
                if not expected.get(key):
                    item.update(status="needs_proof", head=body[:48], tail=body[-48:])
                elif expected[key] == fingerprint and not queue.duplicate(body):
                    save_transcript(directory, e, body, document_id=doc)
                    items.pop(key, None)
                    item.update(status="saved")
                else:
                    item.update(status="mismatch_or_duplicate")
            elif len(matches) == 1:
                item["err_code"] = matches[0].get("err_code")
            result.append(item)
    saved = sum(x["status"] == "saved" for x in result)
    answer: Row = {
        "status": data["status"],
        "saved": saved,
        "files": result,
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    }
    if saved:
        try:
            refresh_progress(root, [(directory, episodes)])
        except (ValueError, OSError):
            answer["warning"] = "请按实际文稿重建进度。"
    return answer
