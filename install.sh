#!/bin/bash
# 可选：安装为 launchd 常驻服务（开机自启、崩溃自动重启、Mac 不休眠）
# 注意：项目目录不要放在 ~/Desktop 等 TCC 保护目录，否则 launchd 启动会卡死
cd "$(dirname "$0")"
DIR=$(pwd)
PY=$(command -v /opt/homebrew/bin/python3 || command -v python3)
UIDN=$(id -u)
mkdir -p ~/Library/Logs

cat > /tmp/com.phoneremote.server.plist <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.phoneremote.server</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/caffeinate</string><string>-is</string>
    <string>$PY</string><string>$DIR/server.py</string>
  </array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/phoneremote-server.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/phoneremote-server-err.log</string>
</dict>
</plist>
PLIST
cp /tmp/com.phoneremote.server.plist ~/Library/LaunchAgents/

if [ -x bin/cloudflared ]; then
cat > /tmp/com.phoneremote.tunnel.plist <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.phoneremote.tunnel</string>
  <key>ProgramArguments</key>
  <array>
    <string>$DIR/bin/cloudflared</string><string>tunnel</string><string>--no-autoupdate</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/phoneremote-tunnel.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/phoneremote-tunnel-err.log</string>
</dict>
</plist>
PLIST
cp /tmp/com.phoneremote.tunnel.plist ~/Library/LaunchAgents/
fi

for s in server tunnel; do
  launchctl bootout gui/$UIDN/com.phoneremote.$s 2>/dev/null
  [ -f ~/Library/LaunchAgents/com.phoneremote.$s.plist ] && launchctl bootstrap gui/$UIDN ~/Library/LaunchAgents/com.phoneremote.$s.plist && echo "· $s 已安装并启动"
done
echo "完成。卸载: ./uninstall.sh"
