#!/bin/bash
UIDN=$(id -u)
for s in server tunnel relay; do
  launchctl bootout gui/$UIDN/com.phoneremote.$s 2>/dev/null && echo "· $s 已卸载"
  rm -f ~/Library/LaunchAgents/com.phoneremote.$s.plist
done
echo "完成（launchd 服务已移除，项目文件未动）"
