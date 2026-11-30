#!/bin/bash
# 手机遥控台 一键启动：服务 + 公网隧道 + 打印链接和二维码
cd "$(dirname "$0")"

# 找 python3
PY=""
for c in /opt/homebrew/bin/python3 python3 /usr/bin/python3; do
  command -v "$c" >/dev/null 2>&1 && [ -x "$(command -v "$c" 2>/dev/null || echo "$c")" ] && PY="$c" && break
done
[ -z "$PY" ] && echo "找不到 python3" && exit 1

mkdir -p data

# 1) 启动服务（如果没在跑）
if lsof -nP -iTCP:8765 -sTCP:LISTEN >/dev/null 2>&1; then
  echo "· 服务已在运行"
else
  nohup caffeinate -is "$PY" server.py > data/server.log 2>&1 &
  echo "· 服务已启动 (pid $!)"
fi
sleep 1

# 2) 下载并启动 cloudflared 隧道（如果没在跑）
CF=bin/cloudflared
if [ ! -x "$CF" ]; then
  echo "· 下载 cloudflared…"
  mkdir -p bin
  ARCH=$(uname -m)
  [ "$ARCH" = "arm64" ] && SUFFIX=darwin-arm64.tgz || SUFFIX=darwin-amd64.tgz
  curl -sL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-$SUFFIX" -o /tmp/cf.tgz \
    && tar xzf /tmp/cf.tgz -C bin 2>/dev/null && chmod +x "$CF" && rm -f /tmp/cf.tgz
fi
if [ -x "$CF" ] && ! pgrep -f "cloudflared.*tunnel" >/dev/null 2>&1; then
  nohup "$CF" tunnel --no-autoupdate > data/cf.log 2>&1 &
  echo "· 隧道已启动 (pid $!)"
fi

# 3) 打印访问方式
sleep 3
"$PY" - <<'PYEOF'
import json, re, subprocess, sys
from pathlib import Path
sys.path.insert(0, 'vendor')
data = Path('data')
key = json.load(open(data / 'config.json'))['key'] if (data / 'config.json').exists() else '?'

def qr(txt):
    try:
        import qrcode
        q = qrcode.QRCode(border=1)
        q.add_data(txt)
        q.print_ascii(invert=True)
    except Exception:
        pass

print()
print('═' * 46)
# 隧道是主路：手机几乎永远和电脑不在一个网络
# 多源探测：start.sh 自启的日志 / launchd 日志 / watcher 维护的链接文件
cfurl = None
cands = []
for lf in [data / 'cf.log', Path.home() / 'Library/Logs/phoneremote-tunnel-err.log', Path.home() / 'Library/Logs/phoneremote-tunnel.log']:
    if lf.exists():
        urls = re.findall(r'https://[a-z0-9-]+\.trycloudflare\.com', lf.read_text(errors='replace'))
        if urls:
            cands.append((lf.stat().st_mtime, urls[-1]))
if cands:
    cfurl = f'{max(cands)[1]}/?key={key}'
if cfurl:
    print(f'🌍 手机用这个（4G/5G/任何网络都能连）:\n   {cfurl}\n')
    qr(cfurl)
    print('   扫码后添加到主屏幕就是 App。地址在电脑重启后会变，')
    print('   变了就再运行一次 ./start.sh 重新扫码。')
else:
    print('🌍 隧道正在建立，10 秒后再运行 ./start.sh 查看链接')
print()
# 局域网是加分项：人在家时直连更快
lan = None
for iface in ('en0', 'en1'):
    r = subprocess.run(['ipconfig', 'getifaddr', iface], capture_output=True, text=True)
    ip = r.stdout.strip()
    if ip.startswith(('192.168.', '10.', '172.')):
        lan = ip
        break
if lan:
    print(f'🏠 在家同一 Wi-Fi 也可以直连（更快）: http://{lan}:8765/?key={key}')
print('═' * 46)
print('口令不外发、不进 git。停止服务: ./stop.sh')
PYEOF
