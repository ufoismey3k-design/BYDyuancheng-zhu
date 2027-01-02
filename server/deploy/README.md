# 部署到 Linux 主机

纯 Python 标准库，无第三方依赖；Python 3.8+ 即可（3.10+ 最佳）。

## 目录

```
bydkz/            代码
bydkz.ini         配置（凭据已加密到 secrets.enc，ini 无明文账号/密码/PIN）
deploy/
  install.sh      一键安装：收集凭据 → 加密写入 secrets.enc → 生成令牌 → systemd 开机自启
  bydkz.service   systemd 单元
  Caddyfile       反代 + 自动 HTTPS（推荐）
  nginx.conf.example
```

## 步骤

1. 上传整个 `bydkz/` 目录到主机（如 `/tmp/bydkz`）。
2. `sudo bash /tmp/bydkz/deploy/install.sh`（默认装到 `/opt/bydkz`）。
   - 按提示输入车主手机号、登录密码、6 位控车 PIN；
   - 可选：输入高德 Web服务 key（回车跳过，之后可补填）；
   - 脚本最后打印 `API_TOKEN=`，填到手机 App「设置 → API 令牌」。
3. 域名加 A 记录指向主机公网 IP；安全组/防火墙放行 80、443。
4. 装 Caddy：`apt install -y caddy`，把 `deploy/Caddyfile` 放到 `/etc/caddy/Caddyfile` 后 `systemctl reload caddy`。
5. 手机 App：设置页填 `https://`、`api.你的域名`、API 令牌，点「测试连接」。

## 定位页与高德 key（可选）

服务端 `gps1`（App「轨迹」页）会显示车辆位置：

- **有高德 key**：高德静态地图 + 逆地理中文地址；
- **没有 key**：自动降级为免 key 简易地图（CARTO/OSM 瓦片拼图）+ 经纬度 + 「在高德地图打开」链接，不影响使用。

申请与填写（key 只保存在服务器，不经过公网页面）：

1. 打开 https://lbs.amap.com 注册/登录并完成个人实名认证；
2. 控制台 → 应用管理 → 我的应用 → 创建新应用 → 添加 Key → **服务平台选「Web服务」**；
3. 在主机上执行（root）：
   ```bash
   cd /opt/bydkz
   python3 -m bydkz.cli amap <你的32位key>   # 写入 bydkz.ini 的 [server] amap_key
   systemctl restart bydkz
   python3 -m bydkz.cli amap show            # 查看（脱敏）
   python3 -m bydkz.cli amap clear           # 清除，回到免 key 简易地图
   ```
   也可以 `BYDKZ_AMAP_KEY=<key>` 环境变量注入（优先级高于 ini）。

个人认证开发者 Web服务 API 免费额度：逆地理编码 5000 次/日、静态地图同量级（以控制台为准）；服务端只在打开定位页时各调用一次。免 key 地图的瓦片由服务器拉取并内嵌，页面不暴露任何 key。

## 轨迹记录（自动，默认开启）

服务启动后会在后台自动记录行程（`tracker.py`），写入 `track.db`，无需额外配置。`bydkz.ini` 的 `[server]` 可调：

| 配置项 | 默认 | 说明 |
|---|---|---|
| `track_enabled` | 1 | 是否启用后台轨迹记录 |
| `track_moving` | 30 | 行驶中采样间隔（秒） |
| `track_parked` | 300 | 停车后探测间隔（秒） |
| `track_park_after` | 1800 | 停稳多久后休眠（秒，休眠后不再请求） |
| `track_wake_window` | 600 | 外部请求唤醒后保持探测的时长（秒） |
| `track_daily_max` | 800 | 每日定位请求上限 |

- 打开 App「轨迹」页 / 刷新定位 / 查车况 / 控车 / 近场蓝牙解锁都会唤醒休眠中的记录器；
- `python3 -m bydkz.cli track` 查看本地行程，`cli gps` 查一次定位；
- 高德静态图 `paths` 折线用于轨迹地图；未配置 key 时用免 key 瓦片 + SVG 折线兜底；
- **保留策略**：超过 `track_keep_days`（默认 365 天）的数据不自动删除，面板「位置/轨迹」会提示“保留一年 / 导出 GPX·JSON·CSV / 丢弃”，命令行对应 `cli track expire|keep|export|drop`；导出文件可直接导入高德、两步路等；
- **远程查看**：`python3 -m bydkz.cli web gps1` 打印 120 秒有效的签名轨迹页链接（手机浏览器直接打开）；`cli web panel` 打印面板地址/SSH 隧道命令；`[server] public_url` 配对外地址（如 `http://IP:8889`）。

## 自测

```bash
curl -s http://127.0.0.1:8889/ping
# 车况/定位等接口需 HMAC 签名，见 server/README.md；或用 App「测试连接」自检
```

## 运维

- 日志：`journalctl -u bydkz -f`；访问日志在 `/opt/bydkz/bydkz_access.log`
- 配置改动：`bydkz.ini` 修改后 `systemctl restart bydkz`
- 更新代码：重新上传后重跑 install.sh（或直接覆盖 `bydkz/` 后 `systemctl restart bydkz`）
- 令牌管理：`python3 -m bydkz.cli token list|add|reset|revoke|enable|rm`

## 安全提醒

- `bydkz.ini` 里没有任何明文账号/密码/PIN（加密在 `secrets.enc`，主密钥 `master.key`，均 0600）；
- 接口默认 HMAC 签名 + 防重放，控车等危险指令需先 `arm`；
- 生产环境把 `host` 保持 `127.0.0.1`，只经反代对外；不要把 8889 直接暴露公网。

## Web 面板（默认关闭，HTTPS 就绪后再开）

安装后面板是**关闭**状态（访问 `/panel` 返回 404）。等域名 HTTPS 反代就绪后再开启：

```bash
cd /opt/bydkz
python3 -m bydkz.cli admin <至少6位密码>   # 设置/重置面板管理密码
python3 -m bydkz.cli panel on              # 开启面板
systemctl restart bydkz
python3 -m bydkz.cli panel status          # 查看状态
```

访问闸门（即使开了面板，也不会在公网明文暴露密码）：

- 仅允许 **本机**（推荐 SSH 隧道：`ssh -L 8889:127.0.0.1:8889 root@<主机>`，浏览器打开 `http://127.0.0.1:8889/panel`）或 **HTTPS 反代**（Caddy/Nginx 带 `X-Forwarded-Proto: https`）访问；
- 其他公网明文 HTTP 访问一律返回 403；
- 面板包含：概览、控车、位置/轨迹（左免 key 地图 + 右高德地图）、设备管理（令牌列表 + 服务端虚拟设备指纹）、系统（配置/日志/轨迹库统计）。
- 临时调试如需允许局域网 HTTP，可执行 `python3 -m bydkz.cli panel http-on`（不建议长期开启），用完 `panel http-off`。
