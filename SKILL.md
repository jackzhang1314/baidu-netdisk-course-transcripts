---
name: baidu-netdisk-course-transcripts
description: 用百度网盘官方 MCP 查找、递归盘点课程视频，核对同名独立文档或用 Mac 百度网盘播放器批量归档逐字稿。适合按课程名提取、每集存 Markdown、断点续跑、进度对账或抽样验证。
---

# 百度网盘课程逐字稿归档

0.8.0 按用户指定范围保存百度已有文稿，保留网盘层级、编号、标题、原段落和措辞。仅试跑就按指定数量停下。用户给了课程目录或名称并要求提取时，默认处理所选范围内的全部课节。整理稿另存。

## 先找续跑位置

- **继续已有课程**。从归档根目录的「百度网盘归档总览.md」进入课程。用已有清单的网盘路径和原 archive_name（若有）直接调用 resume_capture。仅查看进度时用 course_status(folder, pending_limit=5)。除非用户要同步网盘变化或清单缺失，不重复搜索或扫描。旧版工具无 pending_limit 时读完整状态。
- **批量查找**。多个名称首次调用 prepare_course_batch(names)，保存 batch_id。之后用 resume_course_batch(batch_id)，直到 pending 为零，可先处理已定位项。查不到或失败的最后用 retry_unresolved 重试一轮，遇到限流用 limit=1。不要无限重试。course_batch_status 提供全量对账。旧版工具可重复传入原名称列表。
- **单门新课**。名称用 find_course_folders，已知绝对路径就直接用。重名先根据父目录、编号或用户提供的截图核对，仍无法确定再让用户选。批次内用 choose_course_batch_folder 记住选择。
- **首次盘点**。仅对选定范围调用 scan_course_tree，按 courses 顺序处理各有视频的目录。续跑用 course_tree_status。需要续写指定本地目录时，用 scan_course、course_status、resume_capture，并传相同的 archive_name。

## 整课和多课

- 新单课已知绝对路径，优先 resume_capture(folder, archive_name, sync=true, limit=100)。自动扫描本层视频并用同一份列表检查文档及身份，直接返回 player_url。只查一个目录。递归仍用 scan_course_tree。需要检查新增时才再次 sync。远端读取失败时已有清单可用 sync=false 恢复。不要在身份冲突时强行改写清单。
- 多门课先盘点全部选中目录，调用 capture_queue(courses=[{"folder":"/课程甲"},{"folder":"/课程乙","archive_name":"旧资料"}], start=true)，记录 queue_id。使用返回的 job 执行单课。在 stop 或 refill 后，确认没有未提交内容再用 capture_queue(queue_id=原编号,start=true) 续跑，按 job.folder 核对和定位客户端目录。顶层 refill 为 true 时按原编号继续，试跑遵守剩余数量。没有 job 且无需 refill 时查 blocked、review 和 deferred，不把待复查当完成。登录失效或遇到工具中断时保留编号和进度。
- 完成后调用 audit_course(folder, archive_name)，分别报告正文、异常提示和时长样本数。质量提示只用于抽查，原文保留。用户指定只读检查时不启动采集。

## 连续保存

1. 已有清单直接调用 `resume_capture(folder, archive_name)`。默认只取 10 集。用户指定范围内可设 limit=1–100，试跑按剩余授权数量限制。复用同一个连接，每 10 个待办 ID 一组调用百度官方 file_meta。缺行时自动分页查询 file_video_list。查看 remote 的 verified、mismatch 和 unavailable。位置变化先暂缓，服务暂不可用时按本地清单核对客户端。摘要、字幕片段和空 content 都不能代替播放器全文。
   - 先看 documents。它列出同目录唯一匹配的 Word 或 PDF。只在有独立核验依据时优先调用 capture_documents。传入原 folder、archive_name、documents（视频 ID 字符串映射到文档 ID 字符串）和 expected_sha256（视频 ID 映射到独立原稿正文去空白后 UTF-8 的 SHA-256 小写十六进制值）。每次 1–5 个，读取会用百度文档解析额度。不得把候选自身的哈希回填当作证据。
   - status 为 running 时原参数再查一次，仍在处理就保留任务。逐个看 files 的结果。仅 saved 计入归档，保存后先重新 resume_capture 取得最新计划。缺凭据、仅有预览、同名歧义、服务不可用、内容截断或不一致时走播放器。用户要求全程不开播放器时把这些课节列为待补。文档目录缓存 5 分钟。仅查视频可传 check_documents=false。
2. 用 Computer Use 在内置浏览器打开本轮 player_url，保留窗口。按 [播放器操作](references/computer-use.md) 使用 [播放器辅助函数](references/player-step.js)。从原目录打开第一集，其后只在「视频 → 选集」中精确匹配下一集文件名。排除推荐区。播放器标题、文稿面板文件 ID、首尾、连续两次正文均通过后才提交。每次操作只执行一次 step，短操作会直接提交，只有返回 submit 时才需要下一步提交。每次 Computer Use 调用只执行一次 step，不要附加窗口查询或串联下一集。recheck 时继续同一个 step，resume 时从磁盘恢复。回执提供下一节。按用户指定数量停止，禁止因队列还有课节扩大范围。
3. 空白、旧面板、无入口和切集延迟交给队列。根据返回状态继续短调用。短暂的切集和面板加载各可先复查一次，每阶段最多向队列提交 3 次异常观察，连续出现同一异常时计入本地已等待时间，满 5 秒在下次观察提前结束该阶段。空白或旧面板最多刷新一次，再重开一次。仍无稿就记下原因，继续其他课节。发现截断优先用下面的复制流程补齐，无法证实完整时保留暂缓。不要生成新文稿、下载视频或自行转写。
4. action 为 refill 就用原参数续取下一组。stop 后用完整 course_status 对账。missing 含 deferred，remaining 为可自动继续数。旧格式 unverified 和冲突 conflict 均保留。需要补查时，只把已确认值得重试的暂缓 ID 字符串传给 retry_ids。用 stop_capture 关闭本机页，交付目录、已保存数、本次新增数、待处理课节和原因。

需要测速时，从首次 step 开始到最后回执按实际时间计，单列准备耗时、异常中断和完成数。课程下 .baidu-timing.jsonl 保存各次提交时的累计计数，不要把同一课节多条累计值相加。只报告实测范围内的结果。

## 中断恢复与备用流程

- 一旦播放器控制中断、窗口失效、页面过期或提交结果不明，控制恢复后主动重新调用 resume_capture，沿用路径和 archive_name。不等用户再说继续。重新绑定本轮页面和播放器，按新的 next 继续。磁盘已保存的跳过，未保存的重新读取。恢复时不传 retry_ids，不要重扫全课。无法恢复登录或授权时保留进度并说明阻碍。
- 复制长稿时用返回的 url 打开 Safari 单集页。按操作说明取首尾锚点和截断标记，用播放器「复制」粘贴全文，核对回执。少量已核实完整的短稿可用 batch_url。切回连续模式前重新调用 resume_capture。旧进程没有新工具时，用已注册命令新起 stdio 进程，或用 start_capture 和 course_status 逐集恢复。
- 进度报告更新失败时先检查文件和同名文档，再运行 refresh_archive_progress。报告重建不改变正文或暂缓记录。扫描发现原有目录或课节缺失时保留旧清单。
- 使用 baidu-course-transcripts MCP。缺工具先查 Codex、uv、项目依赖、启动路径和本机凭证，见 [安装说明](https://github.com/jackzhang1314/baidu-netdisk-course-transcripts#安装到-codex)。Mac 客户端登录与 MCP 授权互相独立。登录失效时保留进度，在正式登录页面提示用户完成登录。
