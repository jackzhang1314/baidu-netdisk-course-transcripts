---
name: baidu-netdisk-course-transcripts
description: 用百度网盘官方 MCP 按外层文件夹名搜索并递归枚举课程视频，并用 Mac 百度网盘播放器的文稿面板批量归档逐字稿，每集保存一个本地 Markdown，支持抽样验证、断点续跑和课节对账。
---

# 百度网盘课程逐字稿归档

从用户指定的课程取课节，逐集保存现成逐字稿。保留课程层级、课节编号、标题和原始转写措辞。用户需要术语校订、分段或摘要时，可另做整理稿。

## 准备

- 复用已配置的 baidu-course-transcripts MCP。找不到工具时，就地检查 Codex、uv、项目依赖、启动路径和本机百度凭证。缺少组件按项目安装说明引导安装。独立的官方 MCP 客户端可选，本项目直接调用官方 MCP。 [安装说明](https://github.com/jackzhang1314/baidu-netdisk-course-transcripts#安装到-codex)
- Mac 客户端登录与 MCP 凭证独立。客户端登录过期时，打开或刷新正式登录页，明确提示用户需要完成的登录步骤，并保留进度。

## 执行

1. 用户只给一个或多个名称时，调用 find_course_folders(names)，无需用户提供绝对路径。唯一匹配可直接用。遇到多个候选时，优先用用户给的上级目录、课程编号或截图定位，仍不能区分时才请用户在候选路径中选择。已知绝对路径可直接使用。
2. 对确定的外层目录调用 scan_course_tree(folder)，逐级列出子目录中的视频，并保留网盘层级及每个系列的目录。按返回的 courses 顺序，用 course_status 和 start_capture 处理各个有视频的目录，已扫描的外层目录可用 course_tree_status 对账。用户点名某门课时，只扫描该目录及它的子目录。需要续写用户指定的本地课程文件夹时，单目录工具 scan_course、course_status、start_capture 可传相同的 archive_name。
3. 调用 start_capture(folder)，用 Computer Use 打开返回的回环保存页。用已登录的 Mac 百度网盘客户端 com.baidu.netdisk 搜索精确视频名，或通过播放器「视频 → 选集」切换。看见预期课节标题后点「文稿」，等待正文出现。新课程可先核对一节，样本通过后按任务范围继续。
4. 从当前播放器辅助功能树读取文稿。面板的 aidraft 元素暴露 fsid 时，将其与清单文件 ID 作精确匹配，再提取其正文子节点。每次切换课节，刷新窗口及控件编号，避免保存上一集残留。多个正文节点按原顺序保留分段。若只有一个合并后的长文字节点，保持原文并说明原分段可能不可恢复。切集过渡、控件失效、缺稿和批量保存按 [Computer Use 操作参考](references/computer-use.md) 处理。
5. 单集可直接填本地表单。批量处理时优先使用 batch_url，把几集已核对的文件 ID 及正文一次粘贴并提交。每批提交后检查各集回执。优先在同一 Computer Use 会话从辅助功能快照取正文再填表，用工具输出报告文件 ID、字符数和结果。表单按清单写入 UTF-8 Markdown，一集一份。
6. 样本逐集核对文件名、文件 ID、正文首尾、字符数及写入结果。批量运行用 course_status(folder) 对账。跳过 saved，逐项处理 missing，核对 unverified（旧格式）和 conflict 的文件归属，处理完成关闭表单 stop_capture。交付课程目录、成功数量和待处理课节。

用户只请求试跑时按指定范围交付。用户仅提供课程文件夹名并要求提取时，默认归档所选目录及其子目录内的全部课节。百度官方 MCP 的视频列表字段可能没有正文，真实样本需核对播放器来源。
