"""Course manifests and verified local Markdown writes."""

import json
import os
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any


@dataclass(frozen=True)
class Episode:
    fsid: str
    title: str
    filename: str
    md5: str = ""


def safe_name(value: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip(" .")
    return value[:65] or "未命名"


def course_path(root: Path, folder: str, archive_name: str | None = None) -> Path:
    if archive_name is not None:
        if safe_name(archive_name) != archive_name:
            raise ValueError("归档目录名须为一个有效的本地目录名。")
        parts = [archive_name]
    else:
        parts = [safe_name(part) for part in folder.strip("/").split("/")]
    result = root.joinpath(*parts)
    if not result.resolve().is_relative_to(root):
        raise ValueError("归档目录不在指定的本地输出目录内。")
    return result


def episode_order(episode: Episode) -> tuple[int, str]:
    prefix = re.match(r"^(\d+)", episode.title)
    return (int(prefix[1]) if prefix else 10**12, episode.title.casefold())


def episodes_for(rows: list[dict[str, Any]]) -> list[Episode]:
    episodes: list[Episode] = []
    filenames: set[str] = {"百度网盘课节进度.md"}
    ids: set[str] = set()
    for row in sorted(rows, key=lambda item: (Path(str(item["filename"])).stem, str(item["fsid"]))):
        fsid = str(row["fsid"])
        if not fsid.isdecimal():
            raise ValueError("网盘文件 ID 无效。")
        if fsid in ids:
            raise ValueError("课程清单存在重复的文件 ID。")
        ids.add(fsid)
        title = Path(str(row["filename"])).stem
        stem = safe_name(title)
        filename = stem + ".md"
        key = unicodedata.normalize("NFC", filename).casefold()
        if key in filenames:
            filename = f"{stem} [{fsid}].md"
            key = unicodedata.normalize("NFC", filename).casefold()
        if key in filenames:
            raise ValueError("存在无法区分的同名文稿，请分开处理。")
        filenames.add(key)
        version = row.get("md5")
        md5 = (
            version
            if isinstance(version, str) and re.fullmatch(r"[A-Za-z0-9]{32}", version)
            else ""
        )
        episodes.append(Episode(fsid, title, filename, md5))
    return sorted(episodes, key=episode_order)


def atomic_write(path: Path, body: str, replace: bool = False) -> None:
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
    ) as pending:
        temporary = Path(pending.name)
        try:
            pending.write(body)
            pending.close()
            if replace:
                os.replace(temporary, path)
            else:
                os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def save_manifest(directory: Path, folder: str, episodes: list[Episode]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "课程清单.json"
    if path.is_symlink():
        raise ValueError("课程清单路径异常。")
    if path.exists():
        old_course, old_episodes = read_manifest(directory)
        if old_course != folder:
            raise ValueError("本地目录已属于另一门课程。")
        old_names = {e.fsid: e for e in old_episodes}
        if old_names.keys() - {episode.fsid for episode in episodes}:
            raise ValueError("本次扫描缺少原清单中的课节，已保留原清单。请核对网盘目录后重试。")
        for episode in episodes:
            old = old_names.get(episode.fsid)
            if old and old.md5 and old.md5 != episode.md5:
                raise ValueError(f"视频版本变化或无法复核（{episode.fsid}），已保留原清单及文稿。")
            if old and (old.filename != episode.filename or old.title != episode.title):
                raise ValueError("已有课程文件的名称发生变化，请先核对清单。")
        if episodes == old_episodes:
            return
    # Keep the episode schema readable by earlier clients.
    rows = []
    versions = {}
    for episode in episodes:
        row = asdict(episode)
        version = row.pop("md5")
        if version:
            versions[episode.fsid] = version
        rows.append(row)
    document = {"course": folder, "episodes": rows, "video_md5": versions}
    atomic_write(path, json.dumps(document, ensure_ascii=False, indent=2) + "\n", replace=True)


def read_manifest(directory: Path) -> tuple[str, list[Episode]]:
    path = directory / "课程清单.json"
    if path.is_symlink() or not path.is_file():
        raise ValueError("请先运行 scan_course 创建课程清单。")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        course = data["course"]
        versions = data.get("video_md5", {})
        if not isinstance(versions, dict) or any(
            not isinstance(v, str) or not re.fullmatch("[A-Za-z0-9]{32}", v)
            for v in versions.values()
        ):
            raise ValueError
        episodes = [Episode(**row, md5=versions.get(row["fsid"], "")) for row in data["episodes"]]
        if not isinstance(course, str) or any(
            not isinstance(e.fsid, str) or not e.fsid.isdecimal()
            or not isinstance(e.title, str) or not isinstance(e.filename, str)
            for e in episodes
        ) or len({e.fsid for e in episodes}) != len(episodes):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"课程清单格式异常，请核对 {directory.name} 的清单。") from None
    return course, episodes


def load_manifest(
    root: Path, folder: str, archive_name: str | None = None
) -> tuple[Path, list[Episode]]:
    directory = course_path(root, folder, archive_name)
    course, episodes = read_manifest(directory)
    if course != folder:
        raise ValueError("归档目录对应另一门课程。")
    return directory, episodes


def header(episode: Episode, document_id: str | None = None) -> str:
    title = " ".join(episode.title.splitlines())
    if document_id is not None:
        if not document_id.isdecimal():
            raise ValueError("独立文档 ID 无效。")
        return f"# {title}\n\n> 来源为百度网盘独立文稿，视频 ID 为 `{episode.fsid}`，文档 ID 为 `{document_id}`。\n\n"
    return f"# {title}\n\n> 来源为百度网盘播放器「文稿」，文件 ID 为 `{episode.fsid}`。\n\n"


def archive_path(directory: Path, episode: Episode) -> Path:
    if Path(episode.filename).name != episode.filename or not episode.filename.endswith(".md"):
        raise ValueError("文稿文件名无效。")
    path = directory / episode.filename
    if path.is_symlink():
        raise ValueError("该文稿路径为符号链接。")
    return path


def verified_body(episode: Episode, current: str) -> str:
    prefix = header(episode)
    if current.startswith(prefix):
        return current[len(prefix) :].strip()
    lines = current.split("\n", 4)
    if len(lines) == 5:
        doc = lines[2].split("`")[-2:-1]
        if doc and doc[0].isdecimal() and current.startswith(header(episode, doc[0])):
            return lines[4].strip()
    return ""


def archive_status(directory: Path, episode: Episode) -> str:
    path = archive_path(directory, episode)
    if not path.exists():
        return "missing"
    if not path.is_file():
        return "conflict"
    current = path.read_text(encoding="utf-8")
    prefix = header(episode)
    if verified_body(episode, current):
        return "saved"
    legacy_heading = prefix.split("\n", 1)[0] + "\n\n"
    if current.startswith(legacy_heading) and current[len(legacy_heading) :].strip():
        return "unverified"
    return "conflict"


def save_transcript(
    directory: Path, episode: Episode, raw: str, *, document_id: str | None = None
) -> dict[str, Any]:
    body = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not body or "\x00" in body:
        raise ValueError("文稿为空或包含无效字符。")
    path = archive_path(directory, episode)
    document = header(episode, document_id) + body + "\n"
    try:
        atomic_write(path, document)
    except FileExistsError:
        if not path.is_file() or path.read_text(encoding="utf-8") != document:
            raise ValueError("同名文件已存在且内容不同，原文件保留。") from None
    if path.read_text(encoding="utf-8") != document:
        raise ValueError("落盘校验失败。")
    return {"file": str(path), "characters": len(body), "fsid": episode.fsid}
