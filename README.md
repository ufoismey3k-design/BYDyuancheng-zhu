# BYD远程 (BYDyuancheng-zhu)

### 把比亚迪控车搬回自己的服务器：自托管服务端 + 轻量安卓客户端

*一台常驻 Linux 主机替你登录官方云、下发指令；手机只跟你的服务器说话，凭据只留在自己主机。*

[![License: MIT](https://img.shields.io/badge/License-MIT-2ea44f.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?logo=python&logoColor=white)](server/bydkz)
[![Android](https://img.shields.io/badge/Android-8.0%2B-3DDC84?logo=android&logoColor=white)](android)
[![Platform](https://img.shields.io/badge/Platform-Linux-333333?logo=linux&logoColor=white)](server/deploy)
[![Self-hosted](https://img.shields.io/badge/Self--hosted-yes-F4B400)](server/deploy)

[产品定位](#为什么做-byd远程) · [核心能力](#核心能力) · [系统架构](#系统架构) · [快速开始](#快速开始) · [参与贡献与交流](#参与贡献与交流)

* * *

## 为什么做 BYD远程？

市面上的第三方控车方案，要么把账号密码交给闭源的桌面 exe，要么手机直连官方云、把 6 位控车密码明文拼进 HTTP URL。我们只想把车控握在自己手里：**服务端开源可审计、凭据只留在自己主机、手机端零密钥。**

| 维度 | 官方比亚迪 App | 原版 Bydkz（闭源 PC 端） | **BYD远程** |
|---|---|---|---|
| **数据与凭据** | 官方托管 | 账号密码交给闭源加壳 exe | **凭据加密存于自己的服务器，APK 不存控车密码** |
| **通信鉴权** | 官方 SDK | 6 位 PIN 明文拼进 HTTP URL | **逐请求签名鉴权，令牌不出现在 URL 里** |
| **误触防护** | 无 | 无 | **解锁/锁车/空调等敏感指令需二次确认** |
| **部署形态** | 装 App 即用 | 必须 Windows + 管理员 + 内核驱动 + 系统证书 | **纯 Python 标准库服务端，Linux 一键部署；APK 只认你自己的地址** |
| **可控性** | 不可改 | 闭源、停更 | **MIT 开源；多手机可分别授权，丢失可单独吊销** |

## 核心能力

### 1. 车控中心

- **基础车控**：解锁车门（`jscm`）、解锁上电（`jssd`）、智能解锁/上电（`znpd`/`znpds`）、锁定车辆（`sdcm`）、仅双闪（`clsd`）、闪灯鸣笛（`sdmd`）、车窗透气（`cctq`）、一键关窗（`gbcc`）、开/关后备箱（`hbxk`/`hbxg`）。
- **温控与空调**：主/副驾座椅通风加热独立开关、开空调（默认 25℃）、一键熄火；预约充电（接口已预留，待接入）。
- **指令回执**：点按立即下发，返回结果由服务端解析后回传。

### 2. 实时车况可视化

- **`ssck` 原始数据**：电量、纯电续航、门锁、车窗/天窗、后备箱、四轮胎压、充电枪、预计充满时间、总里程、平均能耗等 100+ 字段。
- **`ssck1` 可视化页面**：服务端把车况渲染成手机友好的 HTML 卡片页，App 车况页用 WebView 直接展示；充电状态优先取官方 `smallUiSmartChargeTips` 文案（“正在充电 / 已预约充电”）。
- **车辆定位与轨迹页（`gps1`）**：服务端返回经纬度，App「轨迹」页签用 WebView 展示。**后台自动记录行程**（行驶中约每 30 秒一个轨迹点，停车后降频、停稳约 30 分钟后休眠不再请求）；页面显示最近一次行程的轨迹地图（高德静态图折线，或免 key 简易地图 + SVG 折线）、今日行程次数/里程/时长与最近行程列表。配置高德 Web服务 key 后同时显示中文地址；**不填 key 也能用**。key 只存服务器，用 `python3 -m bydkz.cli amap <key>` 设置（或部署时输入），不经过公网页面。

### 3. 蓝牙近场无感解锁

- **常驻通知保活**：前台服务持续扫描已绑定的车辆蓝牙（如 `BYD BLE3`），通知栏实时显示信号强度、当前区域与扫描档位；远处低功耗、靠近自动提速，过阈值后降回省电。
- **RSSI 阈值自动控车**：信号强于解锁阈值自动解锁（可选“解锁并上电”），弱于锁定阈值自动锁车。
- **防车内误锁**：自动锁车前先确认车辆确实已停用——手机仍连着车机蓝牙（A2DP/通话）说明车在运行则跳过；否则向服务端查询 `inuse`（车辆已上电/有速度/刚移动）仍在使用也跳过，停稳熄火后才锁。GATT 仍连着不判离开，离开判定放宽到 60 秒；手动指令不受限制。
- **指令来源标记**：手动指令带 `m=M`（界面/通知栏主动操作，服务端直接放行），自动指令带 `m=A`（服务端另有 60 秒位移闸门兜底，车辆刚移动时拒绝并提示“防误锁”）。
- **GATT 到达唤醒**：对已绑定车辆发起 `connectGatt(autoConnect)` 白名单直连，车端一广播即自动连接并每 2 秒读一次 RSSI；熄屏扫描被系统节流时也能及时解锁，断开 2 秒后自动重连。
- **设备按信号排序**：扫描列表从强到弱排列，已绑定标 `✓`、最强候选标 `⭐`，停车场里一堆 BYD 蓝牙也能一眼找到自己的车。

### 4. 服务端 Web 面板与轨迹库

- **管理面板 `/panel`**：概览、控车、位置/轨迹（免 key 简易地图 + 高德地图并排）、设备管理（授权令牌列表与设备说明、服务端虚拟设备指纹）、系统状态；**安装后默认关闭**，等 HTTPS 反代就绪后 `byDKZ.cli panel on` 开启；开启后仅允许本机（SSH 隧道）或 HTTPS 反代访问，公网明文 HTTP 返回 403；PBKDF2 管理密码 + HMAC Cookie + CSRF。
- **本地轨迹库**：SQLite `track.db`（0600）保存定位点与行程，只存自己服务器；后台记录器按行驶/停车自适应采样，每日请求有上限，休眠后由打开轨迹页/车况/控车唤醒；面板「位置/轨迹」页可看本地行程与轨迹地图。
- **满一年由你决定**：超过 365 天的数据**不自动删除**，面板「位置/轨迹」会提示：保留一年 / 导出 GPX·JSON·CSV / 丢弃；命令行 `cli track expire|keep|export|drop` 同样可用，导出的 GPX 可直接导入高德、两步路等。
- **远程看轨迹**：`python3 -m bydkz.cli web gps1` 打印 120 秒有效的签名链接，手机浏览器直接打开；`cli web panel` 给面板地址与 SSH 隧道命令。
- **风控友好**：默认采样频率远低于原版 PC 工具的 1–2 秒/次轮询；每次部署随机生成唯一设备指纹，不沿用共享默认指纹。

### 5. 自托管与凭据隔离

- **部署期收集凭据**：`install.sh` 交互询问车主手机号 / 登录密码 / 6 位控车 PIN，加密保存在服务器本地，`bydkz.ini` 里没有明文凭据。
- **APK 零密钥**：安装包不内置令牌、不含服务器地址；地址与令牌都在设置页手填，源码仓库可公开。

### 6. 多设备与可控性

- **多手机支持**：每部手机一个令牌，服务端本机可随时新增、重置或吊销，互不影响。
- **访问保护**：内置失败次数限制与令牌校验，细节见服务端源码。

## 系统架构

```text
┌────────────────────┐        签名请求              ┌──────────────────────────────────────┐
│  BYD远程 APK        │  GET /byd?id=xx&ts=&n=&sign= │  bydkz 服务端（Python 标准库）          │
│  ├ 控制 / 车况 / 设备 │ ───────────────────────────▶ │  ├ 鉴权与敏感指令二次确认                │
│  ├ 设置：地址 + 令牌  │ ◀─────────────────────────── │  ├ 凭据：本地加密保存                    │
│  └ 近场感应前台服务   │        JSON / HTML           │  ├ 协议：WBSK 白盒信封 + AES-128 内层     │
└────────────────────┘                              │  └ 令牌：tokens.json（多设备）            │
                                                    └───────────────────┬──────────────────┘
                                                                        │ 直连官方云
                                                                        ▼
                                                    https://dilinksuperappserver-cn.byd.auto
```

## 快速开始

> 服务端只需 **Python 3.8+**（纯标准库，零第三方依赖）；APK 需要 **Android 8.0+**。不依赖任何第三方闭源服务。

### 1. 克隆仓库

```bash
git clone https://github.com/ufoismey3k-design/BYDyuancheng-zhu.git
cd BYDyuancheng-zhu
```

### 2. 部署服务端（Linux）

```bash
sudo bash server/deploy/install.sh          # 默认装到 /opt/bydkz
# 按提示输入：车主手机号、登录密码（不回显）、6 位控车密码 PIN（不回显）
# 脚本会打印 API_TOKEN=xxxxxxxx...，记下来，填到手机 App
```

**Windows / 本地调试（可选）：**

```bash
cd server
python -m bydkz.cli init        # 生成 bydkz.ini 模板
python -m bydkz.cli login       # 测试登录
python -m bydkz.cli serve       # 启动 API（默认 8889）
```

### 3. 安装 APK

- 直接下载 [releases/bydkz-v1.0.21.apk](releases/bydkz-v1.0.21.apk) 安装；
- 或自行构建：
  ```bash
  cd android
  ./gradlew assembleRelease    # 未签名，用你的 keystore 签名后安装
  ```

### 4. 初始化配置

1. 打开 App → **设置**，API 接口选 `http://`，API 地址填 `<主机>:8889`，**API 令牌** 填部署脚本打印的 `API_TOKEN`。
2. 点 **测试连接**，提示“连接成功，令牌有效（owner）”后点 **保存当前配置**。
3. **设备** 页扫描并点选信号最强的 `BYD BLE3` 绑定；**设置** 页打开“近场感应开关”，通知栏出现常驻通知即生效。
4. **车况** 页点刷新查看实时车况；**控制** 页测试车控按钮。

<details>
<summary>⚙️ 可选配置与生产部署（HTTPS、IP 白名单、多手机）</summary>

- **HTTPS 反代**：域名解析到主机后，用 `server/deploy/Caddyfile`（自动 Let's Encrypt 证书）或 `server/deploy/nginx.conf.example` 反代到 `127.0.0.1:8889`，App 设置页改选 `https://`。
- **只监听本机**：生产环境把 `bydkz.ini` 的 `host` 改为 `127.0.0.1`，仅经反代对外。
- **IP 白名单**：`bydkz.ini` 的 `allowed_ips` 填逗号分隔的出口 IP；手机出口 IP 固定时可用。
- **多手机**：在服务器执行 `python3 -m bydkz.cli token add <名称>` 生成新令牌，填到第二部手机；吊销/重置等命令见服务端源码说明。
- **更新车主密码**：重跑 `deploy/install.sh` 并输入新密码，App 里重新填一次新令牌。

</details>

## 技术栈与项目结构

| 模块 | 技术选型 |
|---|---|
| **服务端** | Python 3.8+ 标准库、`http.server`、`urllib`、纯 Python AES-128/256-CBC、WBSK 白盒查表 |
| **安全** | 凭据加密保存、请求签名鉴权、敏感指令二次确认、多设备令牌管理 |
| **安卓客户端** | Java 17、AppCompat 1.7、Material 1.12、WebView、BluetoothLeScanner、前台服务 |
| **部署** | systemd、Caddy / Nginx 反代、`install.sh` 交互式加密配置 |

<details>
<summary>📁 查看仓库目录结构</summary>

```text
BYDyuancheng-zhu/
├── README.md                    # 本文件
├── LICENSE                      # MIT
├── assets/
│   └── logo.svg                 # 矢量图标（篆体“宋”）
├── releases/
│   └── bydkz-v1.0.21.apk         # 最新已签名 APK（不含任何密钥/地址）
├── server/                      # 服务端（纯 Python 标准库）
│   ├── bydkz/
│   │   ├── wbsk.py              # WBSK 白盒 AES 信封（CN 版外层）
│   │   ├── wbsk_tables.py       # WBSK 查表
│   │   ├── aes.py               # AES-128/256-CBC（内层业务体）
│   │   ├── crypto.py            # md5 / sha1Mixed / checkcode
│   │   ├── client.py            # 官方云接口：登录、车况、车控、定位
│   │   ├── tracker.py           # 轨迹记录器：自适应轮询定位 + 行程切分 + 轨迹地图
│   │   ├── store.py             # 本地轨迹库 SQLite（定位点/行程/kv）
│   │   ├── geo.py               # 高德逆地理/静态图 + 免 key 瓦片地图
│   │   ├── panel.py             # 服务端 Web 面板（/panel）
│   │   ├── secrets_vault.py     # 本地凭据加解密
│   │   ├── status_html.py       # ssck1 车况页 / gps1 定位轨迹页
│   │   ├── server.py            # 本地 API：鉴权与命令分发
│   │   └── cli.py               # login/status/ctrl/serve/token ...
│   ├── deploy/
│   │   ├── install.sh           # 交互部署：收集凭据 → 生成配置 → systemd
│   │   ├── bydkz.service        # systemd 单元
│   │   ├── Caddyfile            # HTTPS 反代示例
│   │   └── nginx.conf.example
│   ├── bydkz.ini.example        # 非敏感配置样例
│   └── README.md                # 服务端详细说明
└── android/                     # 安卓客户端源码
    ├── app/src/main/java/com/zhugd/bydkz/
    │   ├── MainActivity.java    # 5 个页签：控制 / 车况 / 轨迹 / 设备 / 设置
    │   ├── Api.java             # 请求签名与接口调用
    │   ├── Prefs.java           # 地址 / 令牌 / 阈值配置
    │   ├── ProximityService.java# 蓝牙近场前台服务
    │   ├── CrashLog.java        # 崩溃/调试日志
    │   └── BootReceiver.java    # 开机自启
    └── app/src/main/res/        # 矢量图标与主题
```

</details>

## 参与贡献与交流

欢迎提交 Issue、建议新功能或直接发起 Pull Request：

- 🐛 [问题反馈与功能建议](https://github.com/ufoismey3k-design/BYDyuancheng-zhu/issues)
- 🔐 发现安全问题请勿公开 Issue，直接私下联系仓库维护者
- 📖 协议与致谢：CN 版 WBSK 白盒信封与接口协议参考公开逆向项目 [BYD-re](https://github.com/pneuma6/BYD-re)

## 许可证

本项目基于 [MIT License](LICENSE) 开源。仅供个人学习研究，与比亚迪官方无关，使用风险自负；登录会占用账号会话（官方 App 可能被挤下线）。如果 BYD远程 对你有帮助，欢迎点亮一颗 **Star** ⭐！
