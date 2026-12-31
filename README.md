# BYD远程 (BYDyuancheng-zhu)

### 把比亚迪控车搬回自己的服务器：自托管服务端 + 轻量安卓客户端

*一台常驻 Linux 主机替你登录官方云、下发指令；手机只跟你的服务器说话——凭据加密落盘、令牌不进 URL、危险指令先过二次确认。*

[![License: MIT](https://img.shields.io/badge/License-MIT-2ea44f.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?logo=python&logoColor=white)](server/bydkz)
[![Android](https://img.shields.io/badge/Android-8.0%2B-3DDC84?logo=android&logoColor=white)](android)
[![Platform](https://img.shields.io/badge/Platform-Linux-333333?logo=linux&logoColor=white)](server/deploy)
[![Self-hosted](https://img.shields.io/badge/Self--hosted-yes-F4B400)](server/deploy)

[产品定位](#为什么做-byd远程) · [核心能力](#核心能力) · [系统架构](#系统架构) · [快速开始](#快速开始) · [安全与鉴权](#安全与鉴权) · [参与贡献与交流](#参与贡献与交流)

* * *

## 为什么做 BYD远程？

市面上的第三方控车方案，要么把账号密码交给闭源的桌面 exe，要么手机直连官方云、把 6 位控车密码明文拼进 HTTP URL。我们只想把车控握在自己手里：**服务端开源可审计、凭据只留在自己主机、手机端零密钥。**

| 维度 | 官方比亚迪 App | 原版 Bydkz（闭源 PC 端） | **BYD远程** |
|---|---|---|---|
| **数据与凭据** | 官方托管 | 账号密码交给闭源加壳 exe | **凭据加密存于自己的服务器（PBKDF2 + AES-256-CBC + HMAC），APK 不存控车密码** |
| **通信鉴权** | 官方 SDK | 6 位 PIN 明文拼进 HTTP URL | **HMAC-SHA256 逐请求签名（令牌不上网）+ 时间窗 + nonce 防重放** |
| **误触/劫持防护** | 无 | 无 | **解锁/锁车/后备箱/空调/熄火等危险指令需先 `arm` 二次确认（120 秒窗口）** |
| **部署形态** | 装 App 即用 | 必须 Windows + 管理员 + 内核驱动 + 系统证书 | **纯 Python 标准库服务端，Linux 一键部署；APK 只认你自己的地址** |
| **可控性** | 不可改 | 闭源、停更 | **MIT 开源；多手机多令牌，丢失可单令牌吊销/重置** |

## 核心能力

### 1. 车控中心

- **基础车控**：解锁车门（`jscm`）、解锁上电（`jssd`）、智能解锁/上电（`znpd`/`znpds`）、锁定车辆（`sdcm`）、仅双闪（`clsd`）、闪灯鸣笛（`sdmd`）、车窗透气（`cctq`）、一键关窗（`gbcc`）、开/关后备箱（`hbxk`/`hbxg`）。
- **温控与空调**：主/副驾座椅通风加热独立开关、开空调（默认 25℃）、一键熄火；预约充电（接口已预留，待接入）。
- **双通道指令**：点按立即下发，返回结果由服务端解析后回传；每次控车自动先过 `arm` 确认窗口。

### 2. 实时车况可视化

- **`ssck` 原始数据**：电量、纯电续航、门锁、车窗/天窗、后备箱、四轮胎压、充电枪、预计充满时间、总里程、平均能耗等 100+ 字段。
- **`ssck1` 可视化页面**：服务端把车况渲染成手机友好的 HTML 卡片页，App 车况页用 WebView 直接展示；充电状态优先取官方 `smallUiSmartChargeTips` 文案（“正在充电 / 已预约充电”）。

### 3. 蓝牙近场无感解锁

- **常驻通知保活**：前台服务持续扫描已绑定的车辆蓝牙（如 `BYD BLE3`），通知栏实时显示 `信号 -52 dBm · 已进入解锁范围 · 解锁≥-60 锁定≤-80`。
- **RSSI 阈值自动控车**：信号强于解锁阈值且过冷却时间自动解锁（可选“解锁并上电”），弱于锁定阈值自动锁车。
- **设备按信号排序**：扫描列表从强到弱排列，已绑定标 `✓`、最强候选标 `⭐`，停车场里一堆 BYD 蓝牙也能一眼找到自己的车。

### 4. 自托管与凭据隔离

- **部署期加密保险箱**：`install.sh` 交互询问车主手机号 / 登录密码 / 6 位控车 PIN，加密写入 `secrets.enc`（主密钥 `master.key` 0600），`bydkz.ini` 无任何明文凭据。
- **APK 零密钥**：安装包不内置令牌、不含服务器地址；地址与令牌都在设置页手填，源码仓库可公开。

### 5. 可审计的鉴权与防误触

- **多令牌体系**：`tokens.json` 每部手机一个令牌，服务端本机命令 `token list/add/reset/revoke/enable/rm` 管理；手机丢失或 APK 泄露，吊销对应令牌即可，不影响其他设备。
- **防爆破**：单 IP 10 分钟错 5 次锁 30 分钟；全网 1 小时错 300 次全局暂停 1 小时。

## 系统架构

```text
┌────────────────────┐        HMAC 签名请求         ┌──────────────────────────────────────┐
│  BYD远程 APK        │  GET /byd?id=xx&ts=&n=&sign= │  bydkz 服务端（Python 标准库）          │
│  ├ 控制 / 车况 / 设备 │ ───────────────────────────▶ │  ├ 鉴权：HMAC + nonce + arm 二次确认     │
│  ├ 设置：地址 + 令牌  │ ◀─────────────────────────── │  ├ 凭据：secrets.enc 解密（AES-256）     │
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

- 直接下载 [releases/bydkz-v1.0.8.apk](releases/bydkz-v1.0.8.apk) 安装；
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
<summary>⚙️ 可选配置与生产部署（HTTPS、IP 白名单、多手机令牌）</summary>

- **HTTPS 反代**：域名解析到主机后，用 `server/deploy/Caddyfile`（自动 Let's Encrypt 证书）或 `server/deploy/nginx.conf.example` 反代到 `127.0.0.1:8889`，App 设置页改选 `https://`。
- **只监听本机**：生产环境把 `bydkz.ini` 的 `host` 改为 `127.0.0.1`，仅经反代对外。
- **IP 白名单**：`bydkz.ini` 的 `allowed_ips` 填逗号分隔的出口 IP；手机出口 IP 固定时可用。
- **多手机令牌**：`cd /opt/bydkz && python3 -m bydkz.cli token add phone2`，把新令牌填到第二部手机；`token revoke phone2` 吊销、`token reset phone2` 重置。
- **二次确认窗口**：`bydkz.ini` 的 `arm_seconds` 默认 120 秒，可调小。
- **更新车主密码**：重跑 `deploy/install.sh` 并输入新密码（会重新生成 `secrets.enc` 与新令牌，App 里重新填一次令牌）。

</details>

## 技术栈与项目结构

| 模块 | 技术选型 |
|---|---|
| **服务端** | Python 3.8+ 标准库、`http.server`、`urllib`、纯 Python AES-128/256-CBC、WBSK 白盒查表 |
| **安全** | PBKDF2-HMAC-SHA256 + AES-256-CBC + HMAC-SHA256 保险箱、HMAC 请求签名、nonce 防重放、arm 二次确认 |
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
│   └── bydkz-v1.0.8.apk         # 最新已签名 APK（不含任何密钥/地址）
├── server/                      # 服务端（纯 Python 标准库）
│   ├── bydkz/
│   │   ├── wbsk.py              # WBSK 白盒 AES 信封（CN 版外层）
│   │   ├── wbsk_tables.py       # WBSK 查表
│   │   ├── aes.py               # AES-128/256-CBC（内层业务体）
│   │   ├── crypto.py            # md5 / sha1Mixed / checkcode
│   │   ├── client.py            # 官方云接口：登录、车况、车控
│   │   ├── secrets_vault.py     # secrets.enc 加解密
│   │   ├── status_html.py       # ssck1 车况 HTML 页
│   │   ├── server.py            # 本地 API：鉴权 / arm / 命令表
│   │   └── cli.py               # login/status/ctrl/serve/token ...
│   ├── deploy/
│   │   ├── install.sh           # 交互部署：问凭据 → 加密 → 生成令牌 → systemd
│   │   ├── bydkz.service        # systemd 单元
│   │   ├── Caddyfile            # HTTPS 反代示例
│   │   └── nginx.conf.example
│   ├── bydkz.ini.example        # 非敏感配置样例
│   └── README.md                # 服务端详细说明
└── android/                     # 安卓客户端源码
    ├── app/src/main/java/com/zhugd/bydkz/
    │   ├── MainActivity.java    # 5 个页签：控制 / 车况 / 轨迹 / 设备 / 设置
    │   ├── Api.java             # HMAC 签名请求 + arm
    │   ├── Prefs.java           # 地址 / 令牌 / 阈值配置
    │   ├── ProximityService.java# 蓝牙近场前台服务
    │   ├── CrashLog.java        # 崩溃/调试日志
    │   └── BootReceiver.java    # 开机自启
    └── app/src/main/res/        # 矢量图标与主题
```

</details>

## 安全与鉴权

### 1. 密钥保险箱

`install.sh` 把手机号、登录密码、控车 PIN 用 `PBKDF2-HMAC-SHA256`（12 万次）派生密钥，`AES-256-CBC` 加密并附 `HMAC-SHA256` 校验，写入 `secrets.enc`；主密钥单独存 `master.key`（0600）。服务启动时解密进内存，`bydkz.ini` 里没有任何明文凭据。

### 2. HMAC 请求签名

每次请求带上时间戳 `ts`、随机串 `n` 和签名 `sign`：

```text
sign = HMAC_SHA256(token, "id|ts|n")
```

服务端校验 ±120 秒时间窗与 nonce 一次性，令牌本身不在网络上传输——HTTP 明文下抓包也只能拿到一次性的签名，无法重放或反推令牌。

### 3. 危险指令二次确认

解锁、上电、锁车、后备箱、车窗、空调、熄火、座椅、预约充电等 23 个指令，必须先在 120 秒内调用过 `id=arm`；否则直接返回 `403 need_arm`，指令不会下发到车。App 在每次点控车按钮前自动先发一次 `arm`，用户无感知。

### 4. 令牌生命周期

```bash
cd /opt/bydkz
python3 -m bydkz.cli token list            # 查看令牌（需服务器 root）
python3 -m bydkz.cli token add phone2      # 给第二部手机生成令牌
python3 -m bydkz.cli token reset phone2    # 重置，旧令牌立即失效
python3 -m bydkz.cli token revoke phone2   # 手机丢失：先吊销
python3 -m bydkz.cli token enable phone2   # 恢复
python3 -m bydkz.cli token rm phone2       # 删除
```

> 服务端接口速查、命令表（32 个 id）与协议细节见 [server/README.md](server/README.md)；部署与 HTTPS 见 [server/deploy/README.md](server/deploy/README.md)。

## 参与贡献与交流

欢迎提交 Issue、建议新功能或直接发起 Pull Request：

- 🐛 [问题反馈与功能建议](https://github.com/ufoismey3k-design/BYDyuancheng-zhu/issues)
- 🔐 发现安全问题请勿公开 Issue，直接私下联系仓库维护者
- 📖 协议与致谢：CN 版 WBSK 白盒信封与接口协议参考公开逆向项目 [BYD-re](https://github.com/pneuma6/BYD-re)

## 许可证

本项目基于 [MIT License](LICENSE) 开源。仅供个人学习研究，与比亚迪官方无关，使用风险自负；登录会占用账号会话（官方 App 可能被挤下线）。如果 BYD远程 对你有帮助，欢迎点亮一颗 **Star** ⭐！
