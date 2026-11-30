# 手机遥控台 — 开发笔记

## 运行与验证
- 启动：`python3 server.py`（端口 8765，env PORT 可改），或 `./start.sh`（含隧道+二维码）。
- 只用 Python 标准库。`compression.zstd`（Python 3.14+）用来读 dsh 会话，缺失时 dsh 自动禁用、其余正常。
- 访问口令在 `data/config.json`（首次启动自动生成）。所有请求必须带 `?key=` 或 `X-Key` 头（icon.svg/manifest.json 除外）；POST 还要 `X-Remote: 1` 头（防 CSRF）。
- 验证：`curl "http://127.0.0.1:8765/api/tools?key=$(python3 -c "import json;print(json.load(open('data/config.json'))['key'])")"`
- 手机尺寸截图：`node dev/shot.mjs <url> <out.png> [宽] [高] [等待ms] [注入JS]`（无头 Chrome 的 --window-size 最小 500px 宽，必须用 CDP 设备模拟）。

## 数据来源与解析
- **Devin**：`~/.local/share/devin/cli/sessions.db`（sqlite，message_nodes 表）。同一消息因分支会重复，按 `message_id` 去重。`created_at` 是 epoch 秒。
- **Codex**：`~/.codex/sessions/**/rollout-*.jsonl`。**用 event_msg/item_completed 流解析**（与原生界面同源），不要用 response_item（那是底层 API 事件，重复且难看）。item 类型：UserMessage/AgentMessage(phase)/CommandExecution(aggregated_output,exit_code,parsed_cmd,duration{secs,nanos})/FileChange(changes{path:{type,content}})/McpToolCall/Reasoning(内容加密)/ContextCompaction。解析前做 `'"item_completed"' in line` 子串预过滤（88MB 文件 3-6 倍提速）。旧格式会话回退 response_item 流。
- **dsh**：`~/.dsh/sessions/*/*/session.v4.jsonl.zstd`，多帧 zstd 要循环解压。系统注入消息（time-context 等）要过滤。
- 终端会话存在 `data/shell/`。

## CLI 调用
- Codex 优先用 ChatGPT.app 自带 CLI（新版本才支持新模型）；`exec` 新会话 / `exec resume <id>` 续聊；**图片 `-i` 参数 resume 也支持**。都要 `--json --skip-git-repo-check --dangerously-bypass-approvals-and-sandbox`。
- Devin：`-p --prompt-file <f> --permission-mode dangerous`，`-r <id>` 续聊。不支持图片参数（降级为文本里写文件路径）。**Devin Desktop 打开的会话被它的 `devin acp` 进程锁定**，`session_locked`；解决：config.json 设 `process_model=daemon` 重启 Desktop。
- dsh headless 需要 DEEPSEEK_API_KEY，桌面版账号登录态复用不了——所以 dsh 目前只读。

## 消息 schema（API 输出）
- `role`: user/assistant/cmd/file/mcp/think/note/tool。
- cmd 卡: cmd,out,exit,status,dur,cwd,kind,path,quiet；file 卡: path,optype,content,extra{old,new}；mcp: server,tool,args,out。
- 分页用索引（`before=i<N>`），不能用时间戳（同毫秒多 item 会碰撞）。
