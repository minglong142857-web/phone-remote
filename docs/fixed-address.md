# 让地址永远不变：三条路

快速隧道（quick tunnel）免账号开箱即用，但电脑重启后地址会变——在家重新扫一次码即可。
如果你不想偶尔扫这一次码，按条件三选一：

## 方案 A：Cloudflare 命名隧道（免费，最推荐有域名的人）

需要一个 Cloudflare 账号（免费）+ 一个托管在 Cloudflare 的域名。

```bash
bin/cloudflared tunnel login          # 浏览器打开，登录免费账号
bin/cloudflared tunnel create phonerc  # 创建命名隧道
bin/cloudflared tunnel route dns phonerc phone.你的域名.com
```

然后创建 `~/.cloudflared/config.yml`：

```yaml
tunnel: phonerc
credentials-file: ~/.cloudflared/<隧道ID>.json
ingress:
  - hostname: phone.你的域名.com
    service: http://127.0.0.1:8765
  - service: http_status:404
```

用 `bin/cloudflared tunnel run phonerc` 替换启动脚本里的快速隧道命令
（常驻用户改 launchd plist 的参数）。地址永久不变。

## 方案 B：Tailscale（免费，最省心，要装 App）

电脑和手机都装 Tailscale（华为手机从官网/F-Droid 下 APK），登录同一账号。
手机浏览器访问 `http://<电脑的100.x地址>:8765/?key=口令`——地址永远不变，
端到端加密，不过任何第三方服务器。唯一的代价是手机上多了一个 VPN 开关
（安卓同一时间只能开一个 VPN，和代理类 App 互斥）。

## 方案 C：自己的服务器做中继（适合已有 VPS 的人）

见 [relay.md](relay.md)。性能最好（尤其国内服务器），完全自主。
