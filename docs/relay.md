# 固定地址中继（进阶可选）

Cloudflare 快速隧道每次重启地址都会变。如果你有一台**带公网 IP 的服务器**（任何最便宜的 VPS 都行），可以搭一个永不变化的固定入口。原理：

```
手机 → https://你的域名 (服务器 nginx) → ssh 反向隧道 → 你的电脑:8765
```

服务器只是转发 TCP 流量，会话数据不落盘、口令不回源存留。

## 1. 电脑端：ssh 反向隧道（常驻）

```bash
ssh -N -T \
  -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
  -o ExitOnForwardFailure=yes \
  -R 127.0.0.1:18765:127.0.0.1:8765 \
  你的用户@你的服务器IP
```

建议用 launchd 常驻（参考 install.sh 里的 plist 格式自己加一个）。

## 2. 服务器端：nginx 转发

```nginx
server {
    listen 443 ssl;
    server_name phone.你的域名.com;
    ssl_certificate     /etc/letsencrypt/live/你的域名/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/你的域名/privkey.pem;
    location / {
        proxy_pass http://127.0.0.1:18765;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_read_timeout 3600s;
    }
}
```

## 3. 告诉遥控台你的固定地址

在电脑的 `data/config.json` 里加两行：

```json
"fixed_url": "https://phone.你的域名.com",
"extra_hosts": ["phone.你的域名.com"]
```

`fixed_url` 会写进 `data/手机链接.txt` 作为推荐地址；`extra_hosts` 允许这个域名的 Host 头（防 DNS rebinding 的白名单）。

## 注意

- nginx 在 docker 容器里跑的话，`127.0.0.1` 指容器自己——要用宿主机桥接 IP，并给 sshd 开 `GatewayPorts clientspecified` 后绑定到桥接网卡地址。
- 转发会经过服务器，所以 nginx 访问日志里可能出现带 key 的 URL——建议给这个 server 块关掉 access_log，或接受这一点（key 本身也可以随时换：改 `data/config.json` 的 key 字段重启即可，旧 key 立即失效）。
