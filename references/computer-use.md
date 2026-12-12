# Mac 播放器文稿批量读取

把选集、打开文稿、核对正文和表单写入拆成几个短调用。同一调用中跨两集反复切换窗口，曾触发 Computer Use 中断。一次切换后以最新辅助功能快照为准，播放页应同时显示目标标题和文稿入口，再点击。标题已经切到新课且旧面板仍在时，核对面板的文件 ID，等待下一次状态观察。遇到控件编号失效时从新的快照重新定位。

有些课节（实测样本中包括一集）正常播放但没有「文稿」入口。可先查看加载是否完成，再重新打开该课节验证一次。若仍无入口，记为「播放器未提供文稿」，继续处理其余课。只有用户同意并提供所需本地媒体或允许转写时，才另走转写流程，交付时标明来源。MCP 的视频列表返回空正文并不能说明播放器缺稿。

## 从播放器的「复制」保存原文

1. 确认标题和文稿面板文件 ID 与清单一致。在普通窗口里用当前截图找到文稿面板上方的两个图标，右侧叠页图标的提示为「复制」。图标可能无可点击的辅助功能节点。使用当前截图里的坐标，窗口变化后重新定位。若读取到「拖拽至此上传」的独立悬浮窗，用客户端「窗口 → 关闭」关闭该悬浮窗，再确认主窗口或播放器。
2. 从文稿快照取正文开头和末端各约 40 个字。把开头、末端锚点和是否截断分别填入单集保存页的 `文稿核对 JSON`，格式为 `{"fsid":"123","head":"正文开头","anchor":"快照末端","truncated":true}`。fsid 用播放器面板里的数字字符串，已放入 JSON 就可以留空表单的 ID 栏。旧版表单仍需单独填写文件 ID。看到范围不完整或句中结尾时标记为 `true`。表单检查粘贴内容的开头、锚点和截断点之后是否还有正文。完整快照用 false，锚点必须位于正文结尾。少于 12 字的完整稿用全文同时填入开头和末端。
3. 在本机 Safari 打开 start_capture 返回的单集表单。点击播放器「复制」后，用 Safari 的系统粘贴快捷键把原文送入正文框，最后检查含本集文件 ID 的成功回执。内置浏览器的虚拟剪贴板与 Mac 系统剪贴板不同。Safari 的辅助功能快照也可能只显示输入框的预览，完整性以本地表单校验和实际 Markdown 为准。必要时先粘贴到新建的本地 TextEdit 临时文档核对首尾。
4. 单独执行切集、打开文稿、复制和保存等短操作。对于已核对的复制稿，优先逐集落盘。工具中断后重新定位播放器和本地表单，从清单里下一节未保存的课节接着跑。

## 从辅助功能快照提取正文

以下函数只解析原样快照和 MCP 清单里的文件 ID。默认返回精简的核对信息，使用 getPlayerDraft(state, fsid, true) 才返回完整快照正文。先核对播放器标题；再把生成的 witness 填入核对栏，切勿用粘贴的正文反推核对信息。客户端可能把多个段落合并成一个长文字节点。遇到 `showing 0-100 of 151 items` 这样的范围提示时，即使正文很长，也先按可能被截断处理。

~~~js
function getPlayerDraft(state, fsid, includeBody = false) {
  if (typeof fsid !== "string" || !/^\d+$/.test(fsid)) return { status: "invalid-id" };
  const rows = state.split("\n");
  const entry = rows.findIndex(
    (line) => line.includes("/aidraft?") &&
      new RegExp(`[?&]fsid=${fsid}(?:&|$)`).test(line)
  );
  if (entry < 0) return { status: "panel-unavailable" };
  const depth = rows[entry].search(/\S/);
  const parts = [];
  let truncated = false;
  for (const line of rows.slice(entry + 1)) {
    if (!line.trim() || line.search(/\S/) <= depth) break;
    const range = line.match(/^\s*\d+\s+(?:container|容器).*\bshowing (\d+)-(\d+) of (\d+) items\b/i);
    if (range && Number(range[1]) > 0) return { status: "missing-head" };
    if (range && Number(range[2]) < Number(range[3])) truncated = true;
    const match = line.match(/^\s*\d+ (?:text|文本) (.+)$/);
    if (match) parts.push(match[1].trim());
  }
  const controls = /^(?:SVIP|复制(?:全文)?|导出(?:文稿)?|下载(?:文稿)?|立即生成|生成文稿)$/;
  const status = /^(?:暂无文稿|暂无内容|正在生成(?:文稿)?|生成中|加载中|加载失败|文稿生成失败)[。！…\s]*$/;
  const body = parts.filter((value) => value && !controls.test(value) && !status.test(value))
    .join("\n\n");
  if (!body || parts.some((value) => status.test(value))) return { status: "pending" };
  truncated ||= /[，、；：,;:…]$|\.\.\.$/.test(body);
  const chars = Array.from(body.replace(/\s/g, ""));
  if (truncated && chars.length < 12) return { status: "pending" };
  const witness = JSON.stringify({
    fsid, head: chars.slice(0, 40).join(""), anchor: chars.slice(-40).join(""), truncated
  });
  if (truncated) return { status: "check-tail", witness };
  return includeBody ? { status: "ready", witness, body } : { status: "ready", witness };
}
~~~

遇到 missing-head，回到文稿开头重新取快照。ready 仅表示未检测到明显截断。如果末句不完整，手动标记 truncated 为 true。提交前核对播放器标题、文件 ID 和正文结尾。遇到 `check-tail`，尝试使用播放器文稿面板自身的「复制」，在本地核对复制内容的开头、结尾和当前课节后再提交。无法证实读到了结尾时，将该节记为「文稿待补全」并继续处理其余课节。已有部分稿时可保留在独立的「待核对」子目录，留出清单对应的正式文件名，供后续续跑补齐。

## 批量表单

使用 start_capture 返回的 batch_url，在「文稿批次 JSON」输入框粘贴 JSON 数组，例如 [{"fsid":"123","body":"试听内容"}]。文件 ID 使用字符串。每批上限为 16 集，表单编码后最多 4,000,000 字节，长稿优先用单集页。每收齐少量课节就提交，逐项检查「已保存并核对」回执，避免控制中断时丢失尚未保存的正文。批量表单和原有单集表单共用同一清单与原子写入，拒绝覆盖不同的同名文件。部分失败时，输入框只保留失败记录，核对后重试。输入的 JSON 本身无效时会保留整批。表单向本机回环地址提交。
