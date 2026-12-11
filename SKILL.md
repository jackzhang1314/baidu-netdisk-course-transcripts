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

1. 用户只给名称时，调用 find_course_folders(names)。目录多时把完整名称列表交给 prepare_course_batch(names)，每次处理一小组并保存批次编号。重复传入同一列表来接着查找，失败项可最后用 retry_unresolved 重试。以 course_batch_status(batch_id) 查看进度，期间可以先归档已定位的目录。重名时优先用上级目录、编号或截图定位，仍无法区分时再让用户选择。批次内用 choose_course_batch_folder 保存已核对的候选路径。已知绝对路径可直接使用。
2. 对确定的外层目录调用 scan_course_tree(folder)，逐级列出子目录中的视频，并保留网盘层级及每个系列的目录。按返回的 courses 顺序，用 course_status 和 start_capture 处理各个有视频的目录，已扫描的外层目录可用 course_tree_status 对账。用户点名某门课时，只扫描该目录及它的子目录。需要续写用户指定的本地课程文件夹时，单目录工具 scan_course、course_status、start_capture 可传相同的 archive_name。
3. 调用 start_capture(folder)，用 Computer Use 打开返回的回环保存页。用已登录的 Mac 百度网盘客户端 com.baidu.netdisk 搜索精确视频名，或通过播放器「视频 → 选集」切换。看见预期课节标题后点「文稿」，等待正文出现。新课程可先核对一节，样本通过后按任务范围继续。
4. 切换课节后以播放器标题和文稿面板的文件 ID 核对身份。用播放器的「复制」取得完整正文和原段落。辅助功能快照可用于核对开头、在截断位置取锚点，确认完整时也可直接读取。切集过渡、粘贴和截断处理见 [Computer Use 操作参考](references/computer-use.md)。
5. 剪贴板方案优先用原生浏览器在本地表单单集粘贴并检查回执。一集验证写入后再切集。已在内存核对的少量文稿也可用 batch_url 一次提交，保存后逐集核对。播放器或浏览器中断时，用 course_status 恢复，跳过已保存课节。
6. 样本逐集核对文件名、文件 ID、正文首尾、字符数及写入结果。批量运行用 course_status(folder) 对账。跳过 saved，逐项处理 missing，核对 unverified（旧格式）和 conflict 的文件归属，处理完成关闭表单 stop_capture。交付课程目录、成功数量和待处理课节。

## 进度与续跑

项目归档根下的「百度网盘归档总览.md」链接到各课程的「百度网盘课节进度.md」和批次查找进度。成功保存每一集时，本地表单自动更新对应课程表和总览。课程表列出所有课节、文件 ID、状态、已保存文件链接和下一项。用户暂停或新会话继续时，先读总览，使用现有课程清单继续待处理课节。如果报告缺失、写入失败或本地文件被移动，调用 refresh_archive_progress 从清单和磁盘重建。报告是运行产物，保存在对应课程目录内。

用户只请求试跑时按指定范围交付。用户仅提供课程文件夹名并要求提取时，默认归档所选目录及其子目录内的全部课节。百度官方 MCP 的视频列表字段可能没有正文，真实样本需核对播放器来源。
