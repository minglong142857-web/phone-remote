# 手机遥控台 · phone-remote

用手机浏览器远程管理电脑上的 **Devin / Codex / DeepSeek Harness / 终端**：看聊天历史、围观正在执行的命令、继续对话、新开任务、换模型、发图片——出门在外也能发号施令。

单个 Python 文件 + 单个 HTML 文件，**只用标准库，零依赖安装**。

![聊天界面](docs/chat.png)

## 它能做什么

- 📱 **四个页签**：Devin、Codex、DSH、终端，会话列表带活动状态点和"正在做什么"摘要
- 💬 **完整聊天历史**：Markdown/代码块/表格渲染，工具调用一张张卡片，点开看完整命令和输出（和桌面原生界面同一数据源）
- ⚡ **实时监控**：运行中的会话 1.5 秒刷新，实时输出流、已用时间、一键停止
- ✏️ **继续对话 / 新开任务**：底部输入框直接发，右下角＋新建会话（可选工作目录和模型）
- 🖼 **发图片**：手机拍照或相册选图，压缩后发给模型（Codex 官方图片通道）
- 🎛 **换模型**：搜索式模型选择器，标明上下文长度和价格
- 🔔 **完成提醒**：任务结束时震动+提示音，切后台时标题栏提示
- 🔍 **会话搜索**、长会话分页加载、粘贴的图片直接显示


### DeepSeek Harness（dsh）说明

dsh 查看历史开箱即用；**发送消息**需要 DeepSeek API key（dsh 官方 headless 模式的限制，桌面登录态不通用）：

1. 到 [platform.deepseek.com](https://platform.deepseek.com) 注册 → API keys → 创建（`sk-` 开头，按量付费，日常遥控一天几毛钱量级）
2. 手机端打开 **DSH** 页签 → 顶部会出现 key 输入框 → 粘贴保存，立即生效
3. key 只存在你自己电脑的 `data/config.json` 里，不上传任何地方

另需在 `~/.dsh/profiles/headless/cordis.patch.yml` 写入权限预设（否则 headless 报 "match no preset"）：

```yaml
- id: permission
  config:
    defaultPreset: danger-full-access
```


## 快速开始

**要求**：macOS，Python 3.9+（读 dsh 会话需要 3.14+，没有的话 dsh 自动禁用，其余不受影响），已安装 Devin / Codex / DeepSeek Harness 中至少一个。

```bash
git clone https://github.com/minglong142857-web/phone-remote.git
cd phone-remote
./start.sh
```

首次启动自动生成随机访问口令，`start.sh` 同时自动启动 Cloudflare 快速隧道（首次自动下载，**不需要注册任何账号**），终端打印二维码：

**🌍 手机扫这个码**——4G/5G/任何网络都能连，这就是主用方式。添加到主屏幕就是 App。

关于地址变化，实话实说：

- 真实场景里手机和电脑**几乎永远不在同一个网络**，所以走隧道，不走局域网。
- 免账号的代价：隧道地址在**电脑重启后**会变（平时 launchd 守护下很稳定）。变了就在家重新扫一次码，手机端口令会自动记住不用重输。
- 想要永远不变的地址，三选一：[Cloudflare 命名隧道（免费需域名）/ Tailscale（需装 App）/ 自己的服务器中继](docs/fixed-address.md)。

**🏠 对了，在家时**：同一 Wi-Fi 下也可以直连 `http://<电脑IP>:8765/?key=<口令>`，更快——但这不是主要场景，只是锦上添花。

## 安全说明（重要）

- 访问口令是**唯一防线**：拿到完整链接等于拿到你电脑的执行权（agent 全部自动放行模式）。不要发给任何人，不要提交进 git。
- 口令和日志在 `data/` 目录，已加入 `.gitignore`。
- 数据流向：手机 ↔ (隧道/直连) ↔ 你的电脑，不经过任何第三方存储。
- 局域网直连默认开启（方便同 Wi-Fi 使用），口令不变依然是必须的。想在不可信网络里禁用：`data/config.json` 加 `"allow_lan": false`。
- 要停止服务：`./stop.sh` 或 `pkill -f server.py`。

## 限制

- **Devin Desktop 打开着的会话**会被它锁定，手机端只读。解决：`~/.config/devin/config.json` 加 `"process_model": "daemon"` 重启 Desktop（项目里 `开启Devin共享模式.command` 可以帮你做）。
- **dsh 只能看不能发**：headless 模式需要 `DEEPSEEK_API_KEY`。有 key 的话放 `~/` 下常见位置或环境变量，欢迎 PR。
- 命令要**执行完**才会出现在历史里（Codex 只记录完成事件），进行中的输出看底部实时卡片。

## 技术原理

纯 Python 标准库 HTTP 服务，直接读取三个工具的本地会话存储：

| 工具 | 数据源 | 发送方式 |
|---|---|---|
| Devin | `~/.local/share/devin/cli/sessions.db` | `devin -p` / `devin -r` CLI |
| Codex | `~/.codex/sessions/**/rollout-*.jsonl` | `codex exec` / `codex exec resume` |
| dsh | `~/.dsh/sessions/*/*/session.v4.jsonl.zstd` | 只读（缺 API key） |
| 终端 | 直接执行 zsh | — |

界面渲染用与 Codex 桌面版同源的 `item_completed` 事件流，所以命令卡片、文件变更、MCP 工具、子代理都和原生界面一致。

更多细节见 [AGENTS.md](AGENTS.md)。

## 截图

| 会话列表 | 运行监控 | 新建任务 |
|---|---|---|
| ![列表](docs/sessions.png) | ![运行](docs/running.png) | ![新建](docs/newsession.png) |

## License

MIT
