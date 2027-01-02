# BYD远程 服务端

纯 Python 标准库实现（Python 3.8+，零第三方依赖），一台常驻主机登录比亚迪 App 账号并直连官方云，对外提供本地 HTTP API 给 BYD远程 APK 调用。

> 仅供个人学习研究，与比亚迪官方无关；登录会占用账号会话，官方 App 可能被挤下线。

## 目录

```
bydkz/
  wbsk.py / wbsk_tables.py   CN 版 WBSK 白盒信封（外层加密）
  aes.py                     纯 Python AES-128/256-CBC（内层业务体）
  crypto.py                  md5 / sha1Mixed / checkcode 等签名工具
  client.py                  官方云接口：登录、车辆、车况、控车
  secrets_vault.py           本地凭据加密保存（secrets.enc / master.key）
  status_html.py             ssck1 车况 HTML 页
  server.py                  本地 HTTP API（鉴权、命令分发）
  cli.py                     命令行入口（login/status/ctrl/serve/token ...）
deploy/                      部署脚本、systemd 单元、反代示例
bydkz.ini.example            非敏感配置样例
```

## 部署（Linux）

```bash
sudo bash deploy/install.sh          # 默认装到 /opt/bydkz
```

脚本会询问车主手机号、登录密码、6 位控车 PIN，加密写入 `secrets.enc`，生成 API 令牌并安装 systemd 服务，最后打印 `API_TOKEN=` 供填入 APK。

本地调试：

```bash
cd bydkz
python3 -m bydkz.cli init       # 生成 bydkz.ini 模板
python3 -m bydkz.cli login      # 测试登录 + 列出车辆
python3 -m bydkz.cli status     # 查询实时车况
python3 -m bydkz.cli serve      # 启动 API（默认 8889）
```

## 配置项（bydkz.ini）

| 项 | 说明 |
|---|---|
| `target_brand` | 1 王朝 / 2 海洋 / 3 腾势 / 4 仰望 / 5 方程豹 |
| `is_owner` | 1=车主本人；0=授权账号（车况/控车需要） |
| `autotype` / `devicename` / `imei_md5` … | 车系名与设备指纹（车控请求字段） |
| `host` / `port` | 监听地址，反代部署时建议 `127.0.0.1` |
| `sign_mode` / `sign_key` | 鉴权方式（默认 `hmac`，令牌在 `tokens.json` 或 `sign_key`） |
| `arm_seconds` | 敏感指令二次确认窗口（秒） |
| `allowed_ips` | 可选来源 IP 白名单，逗号分隔 |
| `amap_key` | 可选：高德开放平台「Web服务」key，用于 gps1 定位页的地图与地址 |

## 本地 API

```
GET http://<host>:8889/byd?id=<命令>&ts=<秒>&n=<随机串>&sign=<签名>
```

- 车况类：`ssck`（原始 JSON）、`ssck1`（HTML 车况页）
- 控车类：见下表（敏感指令会先校验二次确认状态，APK 已自动处理）
- 自检：`check`（验证令牌，不触碰车辆）

| id | 功能 | id | 功能 |
|---|---|---|---|
| ssck / ssck1 | 实时车况（ssck1 为 HTML 页，含车型/VIN） | sdcm / jscm | 锁车 / 解锁 |
| car | 车型信息（VIN/车型/车系/配置/颜色/车牌） | check | 令牌自检 |
| gps / gps1 | 车辆定位 JSON / 定位 HTML 页（高德地图+地址） | arm | 控车前二次确认 |
| znpd / znpds | 智能锁/解锁 | jssd | 解锁上电 |
| ktgb / ktdk9 | 熄火 / 开空调(25℃) | hbxk / hbxg | 开 / 关后备箱 |
| sdmd / clsd | 双闪鸣笛 / 仅双闪 | cctq / gbcc | 降窗透气 / 关全车车窗 |
| ztfk / ztfg | 主驾通风 开/关 | zjrk / zjrg | 主驾加热 开/关 |
| ftfk / ftfg | 副驾通风 开/关 | fjrk / fjrg | 副驾加热 开/关 |
| yycd / yygb | 预约充电（未接入） | cxwz / gps | 车辆定位（经纬度 + GPS 时间戳） |

## 协议要点（CN 版）

- 基址：`https://dilinksuperappserver-cn.byd.auto`，请求头 `version: 511`、`platform: ANDROID`、`BrandFlag: dynasty`
- 外层：`{"request":"<WBSK信封>"}` / `{"response":"<WBSK信封>"}`
- 内层 `encryData`：AES-128-CBC 零 IV 大写 HEX；登录密钥 `MD5(MD5(password))`，登录后内容密钥 `MD5(encryToken)`、签名密钥 `MD5(signToken)`
- 端点：`/app/auth/login`、`/app/auth/getAllListByUserId`、`/vehicleInfo/vehicle/vehicleRealTimeRequest|Result`、`/vehicle/vehicleswitch/verifyControlPassword`、`/control/rc/remoteControl`
- `commandType`：`LOCKDOOR` `OPENDOOR` `OPENTRUNK` `CLOSETRUNK` `OPENAIR` `CLOSEAIR` `FINDCAR` `FLASHLIGHTNOWHISTLE` `CLOSEWINDOW` `DOWNWINDOW` `VENTILATIONHEATING`

## 尚未接入

预约充电（`/control/smartCharge/*`）、行程/轨迹报表（`/tripReport/*`，接口路径已确认，参数待接）、签到（`/club/sea/commonUc/activity/sign/signIn`）、高温消毒指令。

协议与致谢：CN 版 WBSK 白盒信封与接口协议参考公开逆向项目 [BYD-re](https://github.com/pneuma6/BYD-re)。

## Web 面板（/panel）

服务端自带一个管理面板，和 API 同端口（默认 `http://127.0.0.1:8889/panel`）：

- 页面：概览 / 控车 / 位置·轨迹（左免 key 简易地图 + 右高德地图）/ 设备管理（令牌列表 + 服务端虚拟设备指纹）/ 系统（配置、日志、轨迹库统计）；
- **默认关闭**（`panel_enabled = 0`，访问 `/panel` 返回 404）；HTTPS 反代就绪后再开：
  ```bash
  python3 -m bydkz.cli admin <至少6位密码>   # 写入 bydkz.ini 的 admin_hash + panel_secret
  python3 -m bydkz.cli panel on              # 开启面板（默认仅本机/HTTPS 可访问）
  python3 -m bydkz.cli panel status          # 查看状态；panel off 关闭
  python3 -m bydkz.cli panel http-on|http-off  # 是否允许非 HTTPS 远程访问（默认关，不建议开）
  systemctl restart bydkz
  ```
- 访问闸门：本机（SSH 隧道）或带 `X-Forwarded-Proto: https` 的反代才放行，其余公网明文请求返回 403；
- 登录后下发 HMAC 签名 HttpOnly Cookie（12 小时有效）+ CSRF token，写操作校验 CSRF；密码 PBKDF2-HMAC-SHA256；连续输错 5 次锁 10 分钟；
- **安全建议**：面板走明文 HTTP 时不要在公网直接访问，推荐 SSH 隧道 `ssh -L 8889:127.0.0.1:8889 root@<主机>` 后打开 `http://127.0.0.1:8889/panel`，或等域名 HTTPS 反代后再公网使用。

## 轨迹与位置存储

- `track.db`（SQLite，0600，位于 bydkz 目录）：`positions` 记录定位点（同一位置 1 小时内不重复写，保留 365 天）；`trips` 记录 `/tripReport/list` 云端行程报表（保留 730 天，当前授权账号返回空，仅作兼容保留）；`kv` 存轨迹记录器计数；
- **后台轨迹记录器**（`tracker.py`，默认开启）：行驶中每 `track_moving`（默认 30s）查一次定位；停车后降频到 `track_parked`（默认 300s）；距最后一次移动超过 `track_park_after`（默认 1800s）进入休眠、不再请求；打开轨迹页/刷新定位/车况/控车会唤醒，`track_wake_window`（默认 600s）内按停车频率探测，发现位移恢复行驶采样；每日请求上限 `track_daily_max`（默认 800）；
- 行程由本地定位点自动切分：相邻点间隔 > 10 分钟、或隐含速度 > 200 km/h（丢点）就断开，里程不计跳跃段，地图折线与 GPX 导出分段绘制（不连“直线穿越”）；累计里程 ≥ 0.2 km 计为一次行程；`python3 -m bydkz.cli track [天数]` 可查看；轮询失败会缩短重试间隔并在 journalctl 输出 `[track]` 日志；
- `gps1` 轨迹页与面板「位置/轨迹」显示最近行程轨迹地图（高德静态图 `paths` 折线 / 免 key 瓦片 + SVG 折线）、今日统计与最近行程；
- **保留策略**：超过 `track_keep_days`（默认 365 天）的数据不自动删除，面板「位置/轨迹」提示“保留一年 / 导出 GPX·JSON·CSV / 丢弃”，命令行 `cli track expire|keep|export|drop`；导出的 GPX 可导入高德/两步路等；
- **远程查看**：`cli web gps1` 打印 120 秒有效的签名轨迹页链接，`cli web panel` 打印面板地址与 SSH 隧道命令；
- 数据只存在自己的服务器，不上传任何第三方；面板里展示的令牌与 key 均脱敏。

## 防误锁闸门与指令来源标记

- 所有指令可带来源标记 `m`：`M`=手动（用户在 App 界面/通知栏主动操作），`A`=自动（近场感应服务自动发起）；旧版不带标记按兼容处理。
- 锁车指令（`sdcm`，以及 `znpd/znpds` 判定为锁车时）经过闸门：`M` 直接放行；`A` 在车辆最近 60 秒内检测到位移时拒绝；旧版未标记在最近 25 秒内检测到位移时拒绝。拒绝返回 `err_code=VEHICLE_MOVING`。
- `inuse`（只读，不控车）：供 APK 自动锁车前查询车辆是否仍在使用——本地轨迹显示 90 秒内移动过直接返回 `in_use=true`（不调用比亚迪接口）；否则查一次车况，按 `powerGear`（1=已熄火 2=启动中 3=已上电）与 `speed` 判断。
