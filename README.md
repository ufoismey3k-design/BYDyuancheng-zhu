# bydkz — 比亚迪控车 PC 服务端 + 安卓客户端（自研）

第三方、非官方的个人自用项目：一台常驻服务器登录比亚迪 App 账号并直连官方云接口，
手机 App 通过自建 HTTP API 查询车况、下发控车指令、蓝牙近场自动解锁/上锁。

> ⚠️ 仅供个人学习研究，与比亚迪官方无关；使用风险自负，请遵守相关服务条款与法律法规。
> 登录会占用账号会话，官方 App 可能被挤下线（建议用小号授权方式，见原 Bydkz 说明）。

## 组成

```
server/                  Python 服务端（仅标准库，Python 3.8+）
  bydkz/                 协议/加密/HTTP API 实现
  deploy/install.sh      交互式部署：问车主手机号/密码/控车PIN → 加密写入 secrets.enc，生成令牌
  deploy/bydkz.service   systemd 单元
  bydkz.ini.example      非敏感配置样例
android/                 Android 客户端（Java + AppCompat/Material，包名 com.zhugd.bydkz）
releases/                最新 APK（仅保留最新版）
```

## 服务端部署

```bash
sudo bash server/deploy/install.sh        # 默认装到 /opt/bydkz，交互输入手机号/密码/控车PIN
# 记下脚本最后打印的 API_TOKEN，填到手机 App 设置页
```

- 凭据以 PBKDF2 + AES-256-CBC + HMAC 加密存于 `secrets.enc`，主密钥 `master.key`（0600），`bydkz.ini` 无明文凭据。
- 令牌存于 `tokens.json`，每部手机一个，管理命令（需服务器 root）：
  ```bash
  cd /opt/bydkz
  python3 -m bydkz.cli token list | add <name> | reset <name> | revoke <name> | enable <name> | rm <name>
  ```
- 鉴权：每次请求 `sign = HMAC_SHA256(token, "id|ts|nonce")`，120 秒时间窗 + nonce 防重放；
  控车等危险指令需先调用 `id=arm` 打开 120 秒确认窗口。
- 手机丢失/APK 泄露：`token revoke <name>` 或 `token reset <name>`，旧令牌立即失效。
- 后续配 HTTPS（域名 + Caddy/Nginx 反代到 127.0.0.1:8889），见 `server/deploy/`。

## APK 构建

```bash
cd android
./gradlew assembleRelease        # 未签名；用你自己的 keystore 签名，或配置 signingConfig
```

安装后设置页填：接口 `http://`、API 地址 `<主机>:8889`、API 令牌（部署时生成），点“测试连接”。

## 已实现功能

- 车况页：电量/续航/车门/车窗/后备箱/充电枪/预计充满/总里程/胎压等（`ssck1` 渲染 HTML，WebView 展示）
- 控车：解锁/上电/锁车/闪灯(仅双闪、闪灯鸣笛)/车窗透气/关窗/后备箱/座椅通风加热/空调/熄火
- 蓝牙近场：前台服务常驻通知显示实时 dBm 与区域，按 RSSI 阈值自动解锁/上锁；设备列表按信号排序
- 轨迹/预约充电/签到：服务端接口未接入，暂为占位

## 协议与致谢

CN 版 App 的 WBSK 白盒 AES 信封与接口协议参考了公开逆向项目 **BYD-re**（pneuma6/BYD-re 等）及社区资料；
WBSK 查表来自对比亚迪 App 自带 `libwbsk_crypto_tool` 的公开分析。本项目为独立实现，仅供学习。
