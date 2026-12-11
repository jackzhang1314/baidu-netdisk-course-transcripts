# 百度网盘课程文稿归档

把百度网盘课程视频里的现成逐字稿逐集保存为 Markdown。百度官方 MCP 提供视频清单，Codex 的 Computer Use 从已登录的 Mac 网盘播放器读取「文稿」，本地 MCP 负责按目录保存、校验和续跑。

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

如果当前聊天里没有出现新 MCP，可以重新启动 Codex 后开启新聊天。

## 百度账号授权

可复用本机的 BAIDU_NETDISK_ACCESS_TOKEN 环境变量或 ~/.config/baidu-netdisk-mcp/access_token。缺少凭证时，按官方文档的个人限时体验或企业应用流程获取。百度体验页可能同时申请网盘写权限，归档程序只调用网盘读取工具。 [百度网盘官方授权说明](https://github.com/baidu-netdisk/mcp#服务密钥ak获取流程)

    uv run --locked baidu-course-mcp authorize

在本机交互式终端粘贴授权后的完整网址或 Access Token。输入隐藏，凭证以 0600 权限保存。也可以让 Codex 协助完成本机设置，并在百度页面自行确认授权。客户端登录和 MCP 授权是两个独立状态。

## 使用示例

> 用 $baidu-netdisk-course-transcripts 在百度网盘搜「我的短视频课」，按原目录保存全部课节，每集一个 Markdown。

> 用 $baidu-netdisk-course-transcripts 找「课程 A」和「课程 B」两个外层文件夹，只处理这两个目录下面的课程。

可以直接给一个或多个目录名。找到唯一匹配后，MCP 逐层盘点该目录里的视频，每个有视频的系列形成独立课程清单，沿用原层级归档。重名时会返回各候选路径供核对。

批量给课程名时，`prepare_course_batch` 分组查找并把进度写到本地。重新传入同一份课程名列表即可续查。各课程的目录、已归档课节和待处理项可用 `course_batch_status` 核对。经核对的重名候选可以用 `choose_course_batch_folder` 保存。播放端的「复制」可直接粘贴到本机保存页，保存页可验证文稿身份和已知截断点。

每门课有一份课程清单 JSON，各集 Markdown 保留课节编号和标题。目录沿用网盘层级。使用 archive_name 可把文稿续写到已有的本地课程文件夹。批量表单可一次提交少量课节，每集有独立保存回执。归档状态会区分已保存、缺稿、待核对的旧格式和文件冲突。

每次保存会更新课程目录中的「百度网盘课节进度.md」和归档根目录的「百度网盘归档总览.md」。暂停或换会话时，从总览进入课程，按课节进度里的下一项恢复。批次下另有课程名的查找进度。报告遗失时可用 `refresh_archive_progress` 按磁盘已有的清单和文稿重建。

## 测试

    uv sync --locked
    uv run --locked python -m unittest discover -s tests -v

自动测试使用合成内容和本机临时目录，覆盖 100 个课程名的分批查询、续跑、截断校验和进度重建。真实试跑已完成一套 30 节课程的逐集归档和对账，长文稿通过播放器的「复制」补齐。100 门课程的完整播放器归档仍需用实际课程验证。仓库使用 MIT 许可证。
