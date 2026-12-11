"""Maintain local Markdown views of manifests and saved transcripts."""

import fcntl
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from .archive import Episode, archive_status, atomic_write, read_manifest

COURSE_REPORT = "百度网盘课节进度.md"
PROJECT_REPORT = "百度网盘归档总览.md"
MARKER = "<!-- baidu-course-transcripts: generated -->"
COUNTS = re.compile(r"共 (\d+) 节，已保存 (\d+) 节，待处理 (\d+) 节。")
LABELS = {"missing": "待保存", "unverified": "旧稿待核对", "conflict": "文件冲突"}


def label(value: str) -> str:
    return re.sub(r"([\\|`*_[\]<>])", r"\\\1", " ".join(value.splitlines()))


def episode_status(directory: Path, episode: Episode) -> str:
    try:
        return archive_status(directory, episode)
    except (OSError, UnicodeError, ValueError):
        return "conflict"


def write_report(path: Path, lines: list[str]) -> None:
    if path.is_symlink():
        raise ValueError("进度文档是符号链接。")
    if path.is_file():
        with path.open(encoding="utf-8") as current:
            if current.readline().strip() != MARKER:
                raise ValueError("进度文件与用户已有文档同名。")
    atomic_write(path, "\n".join([MARKER, *lines]) + "\n", replace=True)


def write_course_report(directory: Path, episodes: list[Episode]) -> None:
    statuses = [(episode, episode_status(directory, episode)) for episode in episodes]
    total = len(statuses)
    remaining = [(episode, status) for episode, status in statuses if status != "saved"]
    saved = total - len(remaining)
    next_title = (
        f"下一项为 **{label(remaining[0][0].title)}**（{LABELS[remaining[0][1]]}）。"
        if remaining else "当前清单的课节已全部保存。"
    )
    timestamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %z")
    lines = [
        "# 百度网盘课节进度", "", f"课程目录为 **{label(directory.name)}**。",
        "", f"共 {total} 节，已保存 {saved} 节，待处理 {len(remaining)} 节。",
        "", next_title, "", f"更新于 {timestamp}。", "",
        "| 文件 ID | 课节 | 状态 |", "| --- | --- | --- |",
    ]
    for episode, status in statuses:
        title = label(episode.title)
        if status == "saved":
            title = f"[{title}]({quote(episode.filename)})"
        lines.append(f"| `{episode.fsid}` | {title} | {LABELS.get(status, '已保存')} |")
    write_report(directory / COURSE_REPORT, lines)


def write_overview(root: Path) -> Path:
    lines = [
        "# 百度网盘归档总览", "", "点击课程查看逐节状态和续跑位置。", "",
        "| 课程目录 | 课节数 | 已保存 | 待处理 |", "| --- | ---: | ---: | ---: |",
    ]
    totals = [0, 0, 0]
    for path in sorted(root.rglob(COURSE_REPORT)):
        if path.is_symlink():
            continue
        with path.open(encoding="utf-8", errors="replace") as report:
            if report.readline().strip() != MARKER:
                continue
            summary = report.read(2048)
        counts = COUNTS.search(summary)
        if counts is None:
            continue
        relative = path.relative_to(root)
        name = label(relative.parent.as_posix())
        lines.append(f"| [{name}]({quote(relative.as_posix())}) | {counts[1]} | {counts[2]} | {counts[3]} |")
        for i, count in enumerate(counts.groups()):
            totals[i] += int(count)
    lines.insert(4, f"共 {totals[0]} 节，已保存 {totals[1]} 节，待处理 {totals[2]} 节。\n")
    batches = sorted((root / "批量任务").glob("*.md"))
    if batches:
        lines.extend(["", "## 课程批次", ""])
        for path in batches:
            if re.fullmatch("[0-9a-f]{24}", path.stem):
                lines.append(f"- [课程查找进度 {path.stem}]({quote(path.relative_to(root).as_posix())})")
    target = root / PROJECT_REPORT
    write_report(target, lines)
    return target


def refresh_progress(root: Path, courses: list[tuple[Path, list[Episode]]] | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".baidu-progress.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if courses is None:
            courses = []
            for path in sorted(root.rglob("课程清单.json")):
                if path.is_symlink() or not path.resolve().is_relative_to(root):
                    continue
                _, episodes = read_manifest(path.parent)
                courses.append((path.parent, episodes))
        for directory, episodes in courses:
            write_course_report(directory, episodes)
        return write_overview(root)
