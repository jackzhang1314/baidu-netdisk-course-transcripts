# 百度网盘课程文稿归档

把百度网盘课程视频里的现成逐字稿逐集保存为 Markdown。百度官方 MCP 提供视频清单和独立文档读取，Codex 的 Computer Use 从已登录的 Mac 网盘播放器读取「文稿」，本地 MCP 负责按目录保存、校验和续跑。

## 准备

- Mac、[百度网盘 Mac 客户端](https://pan.baidu.com/download)及能操作 Mac 应用的 Computer Use。用存有课程的百度账号登录客户端。
- [Codex CLI](https://developers.openai.com/codex/cli)或支持本地 stdio MCP 的客户端。
- [uv](https://docs.astral.sh/uv/getting-started/installation/) 和 Python 3.11 或更新版本。用 uv --version 检查安装，uv 可以管理 Python。
- 百度官方 MCP 凭证。缺少单独的百度网盘 MCP 客户端时，本项目已集成对官方 MCP 服务的只读调用。

## 安装到 Codex

    git clone https://github.com/jackzhang1314/baidu-netdisk-course-transcripts.git
    cd baidu-netdisk-course-transcripts
    uv sync --locked
    mkdir -p "$HOME/Documents/百度网盘课程文稿"
    codex mcp add baidu-course-transcripts -- "$(command -v uv)" --directory "$PWD" run --locked baidu-course-mcp serve --output "$HOME/Documents/百度网盘课程文稿"
    codex mcp get baidu-course-transcripts

保留检出的目录，Codex 会从这个路径启动 MCP。用于独立项目时，把该项目的 MCP 启动参数 `--output` 指向项目下的「课程文稿」目录。文稿、清单及进度都写到这个位置。其他支持 stdio 的客户端也可以复用相同的启动命令和参数。

如需让 Codex 发现 Skill，在仓库目录执行以下命令。同名文件已存在时，命令保留原文件。

    skill_dir="${CODEX_HOME:-$HOME/.codex}/skills/baidu-netdisk-course-transcripts"
    mkdir -p "$skill_dir"
    mkdir -p "$skill_dir/references"
    cp -n SKILL.md "$skill_dir/SKILL.md"
    cp -n references/computer-use.md "$skill_dir/references/computer-use.md"
    cp -n references/player-step.js "$skill_dir/references/player-step.js"

升级已有安装时，先比对并保留自定义修改，再同步上面三个文件。运行 uv sync --locked，重新加载 MCP 和 Skill。工具列表同时出现 resume_capture 和 capture_documents 后即可使用新版。

## 百度账号授权

可复用本机的 BAIDU_NETDISK_ACCESS_TOKEN 环境变量或 ~/.config/baidu-netdisk-mcp/access_token。缺少凭证时，按官方文档的个人限时体验或企业应用流程获取。百度体验页可能同时申请网盘写权限，归档程序只调用网盘读取工具。 [百度网盘官方授权说明](https://github.com/baidu-netdisk/mcp#服务密钥ak获取流程)

    uv run --locked baidu-course-mcp authorize

在本机交互式终端粘贴授权后的完整网址或 Access Token。输入隐藏，凭证以 0600 权限保存。也可以让 Codex 协助完成本机设置，并在百度页面自行确认授权。客户端登录和 MCP 授权是两个独立状态。

## 使用示例

> 用 $baidu-netdisk-course-transcripts 在百度网盘搜「我的短视频课」，按原目录保存全部课节，每集一个 Markdown。

> 用 $baidu-netdisk-course-transcripts 找「课程 A」和「课程 B」两个外层文件夹，只处理这两个目录下面的课程。

可以直接给一个或多个目录名。找到唯一匹配后，MCP 逐层盘点该目录里的视频，每个有视频的系列形成独立课程清单，沿用原层级归档。重名时会返回各候选路径供核对。

批量给课程名时，`prepare_course_batch` 分组查找并把进度写到本地。可用 `resume_course_batch(batch_id)` 续查，返回本轮变化和剩余数量。原名称列表也能续查。各课程的目录、已归档课节和待处理项可用 `course_batch_status` 核对。经核对的重名候选可以用 `choose_course_batch_folder` 保存。播放端的「复制」可直接粘贴到本机保存页，保存页可验证文稿身份和已知截断点。

每门课有一份课程清单 JSON，各集 Markdown 保留课节编号和标题。目录沿用网盘层级。使用 archive_name 可把文稿续写到已有的本地课程文件夹。批量表单可一次提交少量课节，每集有独立保存回执。归档状态会区分已保存、缺稿、待核对的旧格式和文件冲突。

每次单集保存或整批提交成功后会更新课程目录中的「百度网盘课节进度.md」和归档根目录的「百度网盘归档总览.md」。暂停或换会话时，从总览进入课程，按课节进度里的下一项恢复。批次下另有课程名的查找进度。报告遗失时可用 `refresh_archive_progress` 按磁盘已有的清单和文稿重建。

## 连续归档与断点恢复

> 继续上次的课程，只要百度现成文稿。空白就复查，仍无文稿的先跳过，最后告诉我缺哪几集。

使用 `resume_capture(folder, archive_name, limit=10)`。archive_name 可省略。它先核实本地 Markdown，再按文件 ID 批量查询百度 file_meta，缺行才分页补查 file_video_list，找齐后提前结束。remote 会列出核对成功、变更、未查到和正文候选数量。正文候选仅用来比对去空白摘要值。网盘列表可能只返回字幕片段，也可能没有文字。播放器中的现成文稿仍需核对。离线核对清单时可传 `check_remote=false`。

### 0.7.0 的独立文稿读取

有待办时，视频核对和同目录文档查询并行执行。可用 `check_documents=false` 跳过文档查询。文档列表在当前进程缓存 5 分钟。查看 `document_check` 和 `documents`，同目录、同名且唯一的 DOC、DOCX 或 PDF 才会进入候选。文档查询失败仍可读取播放器。视频文件列表和摘要无法保证提供逐字稿。

`capture_documents` 接受 folder、可选 archive_name、documents 和可选 expected_sha256。documents 形如 `{"123":"456"}`，键是视频 ID，值是独立文档 ID。每次 1–5 份，每份不超过 100 MiB。读取会占用百度文档解析额度。任务编号按文件版本记录在课程目录的 `.baidu-doc-*.json`。running 时使用原参数续查，partial 时逐项看 files。

只有来自独立可信原稿的校验值才可作为 expected_sha256，例如以视频 ID 为键，值为去掉原稿标题和来源行、移除正文所有空白后按 UTF-8 计算的 SHA-256 小写十六进制值。文档首行与课名去空白一致时去掉首行。缺校验值只返回 needs_proof 预览，禁止用预览自身的哈希证明来源。同名课件、截断内容、短期链接、重复正文和不匹配的文档不自动归档。保存的 Markdown 同时注明视频和文档 ID。保存后重新 resume_capture。缺少证据可直接用播放器，用户要求免播放器时保留待补。

### 播放器与耗时

播放器助手用标题和面板 ID 核对课节，优先从当前选集直达下一节。遇到空白或旧面板，按观察次数和经过时间决定刷新和重开。无入口则跳过刷新。仍失败会保留原因，处理下一节。使用方法见 [播放器说明](references/computer-use.md)。

短操作可合并读取和提交。切集或入口暂缺、面板加载各先复查一次，反复失败转入原有重试流程。控制报错先重新定位一次，仍失败时重新核对磁盘。每次提交追加到课程下的 `.baidu-timing.jsonl`，仅记录时间、课节 ID、结果和计数，不存正文或页面地址。steps、calls、switch_ms、blanks、relocations 和 elapsed_ms 均为当前助手在该课节截至提交前的累计值，save_ms 为服务端本次处理时间。计时写入失败不影响已保存的正文。完整测速应包含课节间的操作间隔，并单列准备与中断时间。

课程目录中的 `.baidu-player.json` 保留每个未完成文件的观察次数、阶段和暂缓原因，不存文稿。中断后控制恢复时再调用 resume_capture，自动跳过已落盘的文件。未提交的内容需重新读取。每组结束时按 refill 补下一组。stop 表示可自动处理的队列已空，缺稿及冲突仍需看报告。需要复查暂缓项时传 `retry_ids=["123"]` 将对应项放回正常课节顺序。控制会话退出后没有后台任务。

## 续跑与排错

> 继续上次的课程，只处理未保存的课节。先告诉我还差几集，遇到旧稿保留原文件，最后列出需要我核对的课节。

- 续查课程名每次默认处理 8 个名称，最多 12 个，同时最多 3 个。结果按输入顺序排列，完成一项就保存一项。中断时可以从归档目录「批量任务」下的 JSON 文件名取得批次编号。网络不稳定时用 `limit=1`。待查为零后可用 `retry_unresolved=true` 重试，优先处理尝试次数少的未解决项。
- 续写课程时用 `course_status(folder, pending_limit=5)` 看接下来 5 节和整门课的计数。省略该参数可看全部课节。待核对包含旧稿和冲突，missing 包含暂缓项，pending_limit 只返回未暂缓的缺稿。
- `start_capture` 在同一进程内复用同一份清单的保存页，切换课程前先提交当前输入。把播放器文件 ID 作为字符串放进核对 JSON 可免填独立 ID 栏。已完整显示的稿件核对结尾，已知截断的稿件要求复制内容越过锚点。单集校验失败保留输入。部分成功时，批量页只保留需要重试的记录。关闭或刷新页面前先处理未提交内容。
- 清单发生变化时，旧页面会拒绝写入，重新调用 `start_capture` 核对。重扫少了目录或文件时会保留原索引或对应清单，请先确认网盘是否移动或删除过文件。确需按新目录重新建档，可用独立的输出目录保留原归档。
- 本地保存页只在当前会话复用文件状态。文稿被替换、修改或删除时会重新检查。完整对账和报告重建仍从磁盘读取。保存成功但进度未更新时，先检查同名笔记与目录权限，再重建报告。

## 测试

    uv sync --locked
    uv run --locked python -m unittest discover -s tests -v
    node --test tests/player-step.test.cjs

自动测试使用合成内容和本机临时目录，覆盖 100 个课程名的分批查询、续跑、截断校验和进度重建。真实试跑已完成一套 30 节课程的逐集归档和对账，长文稿通过播放器的「复制」补齐。100 门课程的完整播放器归档仍需用实际课程验证。仓库使用 MIT 许可证。
