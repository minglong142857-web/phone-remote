#!/bin/bash
# 开启 Devin daemon 模式：手机可以与 Devin Desktop 共用同一个会话（不再提示"被占用"）。
# 警告：这会重启 Devin Desktop，正在进行的对话会中断！请在空闲时运行。
echo "⚠️  这会重启 Devin Desktop（当前对话会中断）。5 秒内按 Ctrl+C 取消…"
sleep 5
CFG=~/.config/devin/config.json
python3 - "$CFG" <<'PYEOF'
import json, sys, os
p = sys.argv[1]
c = {}
if os.path.exists(p):
    c = json.load(open(p))
c['process_model'] = 'daemon'
os.makedirs(os.path.dirname(p), exist_ok=True)
json.dump(c, open(p, 'w'), indent=2)
print('✔ 已写入 process_model=daemon 到', p)
PYEOF
echo "正在重启 Devin Desktop…"
osascript -e 'quit app "Devin"' 2>/dev/null
sleep 3
open -a Devin
echo "✔ 完成。此后手机可以向 Desktop 里打开的会话发消息。"
read -n1 -s -r -p "按任意键关闭…"
