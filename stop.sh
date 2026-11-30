#!/bin/bash
pkill -f "caffeinate -is.*server.py" 2>/dev/null
pkill -f "python3 server.py" 2>/dev/null
pkill -f "cloudflared.*tunnel" 2>/dev/null
echo "已停止"
