"""No-script loopback form. Keep submitted text on validation errors only."""

from html import escape

from .progress import CourseSnapshot

STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#f3f6fa;color:#162f45;font:16px/1.55 system-ui,sans-serif}
main{width:min(760px,94%);margin:3vh auto;padding:clamp(16px,4vw,32px);background:white;
border:1px solid #dae3ec;border-radius:16px;overflow-wrap:anywhere}
header,footer{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
h1{font-size:22px;margin:0}a{color:#126459}small{color:#506678}
progress{width:100%;height:12px;accent-color:#087567}
.next{margin:8px 0}pre{white-space:pre-wrap;padding:10px 14px;border-radius:8px;
font:inherit;background:#e7f6ef;color:#095745;margin:12px 0}
.warn{background:#fff1df;color:#893b0d}
label{display:block;font-weight:600;margin-top:12px}
input,textarea{width:100%;background:#fbfcfe;color:inherit;font:400 16px/1.45 system-ui;
border:1px solid #acbccb;border-radius:8px;padding:9px;margin-top:4px;resize:vertical}
:focus-visible{outline:3px solid #4cb3aa;outline-offset:2px}
footer{margin-top:14px}
button{font:inherit;font-weight:600;color:white;background:#09675d;padding:10px 22px;
border:0;border-radius:8px;cursor:pointer}button:hover{background:#064d45}
"""


def render_form(
    snapshot: CourseSnapshot,
    batch: bool,
    message: str,
    values: dict[str, str],
    other: str,
) -> bytes:
    total = len(snapshot.statuses)
    pending = snapshot.pending
    if pending:
        episode = pending[0]
        upcoming = f"下一节 <strong>{escape(episode.title)}</strong> · ID {episode.fsid}"
    elif snapshot.deferred:
        upcoming = "本轮已处理完，请查看课节进度里的暂缓原因。"
    elif snapshot.review:
        upcoming = "没有待保存课节，请在课节进度中核对旧稿或文件冲突。"
    else:
        upcoming = "清单已全部保存。" if total else "当前清单没有视频。"
    if batch:
        switch = "单集保存"
        fields = f"""<label>文稿批次 JSON
<textarea name="batch" required rows="10" autofocus>{escape(values.get("batch", ""))}</textarea></label>
<small>每次最多 16 集。请逐条核对文件 ID 和完整正文。</small>"""
    else:
        switch = "批量保存"
        fields = f"""<label>网盘文件 ID
<input name="fsid" inputmode="numeric" pattern="[0-9]+" value="{escape(values.get("fsid", ""))}"
placeholder="填写播放器文件 ID，或在核对 JSON 中提供 fsid"></label>
<label>文稿核对 JSON（可选）
<input name="witness" value="{escape(values.get("witness", ""))}"
placeholder='{{"fsid":"…","head":"开头","anchor":"末端","truncated":true}}'></label>
<label>文稿正文
<textarea name="body" required rows="7" spellcheck="false"
placeholder="在播放器复制全文，在这里粘贴">{escape(values.get("body", ""))}</textarea></label>"""
    style = ' class="warn"' if values or "暂未更新" in message else ""
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>本地课程文稿保存</title><style>{STYLE}</style></head><body><main>
<header><h1>{escape(snapshot.directory.name)}</h1><a href="{escape(other)}">{switch}</a></header>
<small>已保存 {snapshot.saved}/{total}　待保存 {len(pending)}　暂缓 {len(snapshot.deferred)}　待核对 {snapshot.review}</small>
<progress value="{snapshot.saved}" max="{max(total, 1)}" aria-label="归档进度"></progress>
<div class="next">{upcoming}</div>
<pre role="status" id="result"{style}>{escape(message)}</pre>
<form method="post" autocomplete="off">{fields}
<footer><small>仅保存到本机 · 不覆盖不同内容的同名稿</small>
<button>保存并核对</button></footer></form></main></body></html>""".encode()

def player_form(directory: str, plan: str) -> bytes:
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>连续归档</title><style>{STYLE}</style></head><body><main>
<h1>{escape(directory)}</h1>
<small>播放器助手 · 按本地文稿恢复进度</small>
<pre role="status">{escape(plan)}</pre>
<form method="post" autocomplete="off">
<label>当前课节观察<textarea name="event" rows="4" spellcheck="false" required></textarea></label>
<footer><small>仅提交已核对的当前课节</small><button>同步课节</button></footer>
</form></main></body></html>""".encode()
