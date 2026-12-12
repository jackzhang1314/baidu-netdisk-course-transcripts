---
name: baidu-netdisk-course-transcripts
description: 用百度网盘官方 MCP 查找、递归盘点课程视频，用 Mac 百度网盘播放器的文稿面板批量归档逐字稿。适合按课程名提取、每集存 Markdown、断点续跑、进度对账或抽样验证。
---

# 百度网盘课程逐字稿归档

按用户指定范围保存播放器已有文稿，保留网盘层级、编号、标题、原段落和措辞。仅试跑就按指定数量停下。用户给了课程目录或名称并要求提取时，默认处理所选范围内的全部课节。整理稿另存。

## 先找续跑位置

- **继续已有课程**。从归档根目录的「百度网盘归档总览.md」进入课程。用已有清单的网盘路径和原 archive_name（若有）调用 course_status(folder, pending_limit=5)。只取待保存项和统计，已完成就跳过。除非用户要同步网盘变化或清单缺失，不重复搜索或扫描。旧版工具无 pending_limit 时读完整状态。
- **批量查找**。多个名称首次调用 prepare_course_batch(names)，保存 batch_id。之后用 resume_course_batch(batch_id)，直到 pending 为零，可先处理已定位项。查不到或失败的最后用 retry_unresolved 重试一轮，遇到限流用 limit=1。不要无限重试。course_batch_status 提供全量对账。旧版工具可重复传入原名称列表。
- **单门新课**。名称用 find_course_folders，已知绝对路径就直接用。重名先根据父目录、编号或用户提供的截图核对，仍无法确定再让用户选。批次内用 choose_course_batch_folder 记住选择。
- **首次盘点**。仅对选定范围调用 scan_course_tree，按 courses 顺序处理各有视频的目录。续跑用 course_tree_status。需要续写指定本地目录时，用 scan_course、course_status、start_capture，并传相同的 archive_name。

## 连续保存

1. 对待处理目录调用一次 start_capture。用 Computer Use 在本机 Safari 打开 url，保持该页和播放器可用。核对 next 的课节标题和文件 ID。首次可先试一节，成功后按用户范围继续。
2. 在 Mac 百度网盘客户端 com.baidu.netdisk 里优先用「视频 → 选集」切换，必要时精确搜索视频名。等播放器标题、文稿面板文件 ID 与清单一致，且正文加载完成。操作拆成短调用。详见 [播放器操作与核对辅助函数](references/computer-use.md)。
3. **复制长稿**。从当前文稿快照取得含 fsid、开头、末端和截断标记的核对 JSON，一次填入表单，无需再填 ID。用播放器「复制」和 Safari 系统粘贴提交正文。确认成功回执的 ID、字数及下一节。无需每集重开表单或读取完整课程清单。失败时核对保留的输入，重新复制正确正文。无法证实完整的课节记为待补，继续其他课节。
4. **完整短稿**。已确认标题、ID 和全文结尾时，可将少量已核对正文用 batch_url 一次提交。逐条看回执，仅重试失败项。批量页不代替正文完整性核对。禁止把截断快照当完整稿。
5. 结束时用不带 pending_limit 的 course_status 对账，区分 saved、missing、unverified（旧稿）及 conflict。保留原文件。用 stop_capture 关闭表单。交付目录链接、已保存数、本次新增数及待处理课节和原因。

## 恢复与准备

- 表单中断后调用 start_capture，复用同一进程中的现有课程页。播放器无文稿入口时重新打开一次，仍无入口就记录并跳过。视频列表缺正文不能证明播放器缺稿。未经同意不另做转写。
- 单集保存或一批提交后自动更新「百度网盘课节进度.md」和总览。回执提示进度未更新时先核对实际保存状态，再处理同名文档或目录权限，用 refresh_archive_progress 重建。扫描发现原有目录或课节缺失时先核对，保留旧清单。
- 使用 baidu-course-transcripts MCP。缺工具先查 Codex、uv、项目依赖、启动路径和本机凭证，见 [安装说明](https://github.com/jackzhang1314/baidu-netdisk-course-transcripts#安装到-codex)。Mac 客户端登录与 MCP 授权互相独立。登录失效时保留进度，在正式登录页面提示用户完成登录。
