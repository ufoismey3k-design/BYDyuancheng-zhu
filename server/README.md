# bydkz — 比亚迪控车 PC 端（Python 自研最小版）

复刻第三方工具「比亚迪APP控制 v2.1.6_RC」+ GitHub [Qcby/Bydkz](https://github.com/Qcby/Bydkz) 手机端所需的 PC 侧服务。
纯标准库实现，零第三方依赖（Python 3.10+）。

> ⚠️ 仅用于控制**自己名下/已授权**的车辆。登录会踢掉同账号的手机端会话；请用小号授权的方式（见 Bydkz README）或接受被踢。
> 接口是社区逆向结果，非官方文档，随时可能变更。

## 目录

```
bydkz/
  bydkz/
    wbsk.py         WBSK 白盒 AES 信封（CN 版外层加密），移植自 BYD-re/wbsk.js
    wbsk_tables.py  WBSK 查表（自动生成）
    aes.py          纯 Python AES-128-CBC（内层业务体 encryData）
    crypto.py       md5/sha1Mixed/checkcode 等签名工具
    client.py       云端 API 客户端：登录、车辆、车况、控车
    server.py       本地 HTTP API（8889，/byd?id=xx&sign=yy，兼容 Bydkz APK）
    cli.py          命令行入口
  bydkz.ini         配置（由 init 生成）
  ref/              参考实现（BYD-re 的 client.js / wbsk.js / URLs.md 等）
```

## 快速开始

```bash
cd bydkz
python -m bydkz.cli init          # 生成 bydkz.ini
# 编辑 bydkz.ini：填 username / password / pin（6 位控车密码）
python -m bydkz.cli login         # 测试登录 + 列出车辆
python -m bydkz.cli status        # 查询实时车况
python -m bydkz.cli verify        # 验证控车密码
python -m bydkz.cli ctrl OPENDOOR # 解锁（commandType 见下）
python -m bydkz.cli serve         # 启动本地 API（0.0.0.0:8889）
```

本地 API 调用示例：

```bash
# 解锁（sign 校验见下方说明）
curl "http://127.0.0.1:8889/byd?id=jscm&sign=<sign>"
```

## 协议要点（CN 版）

- 基址：`https://dilinksuperappserver-cn.byd.auto`，请求头 `version: 502`、`platform: ANDROID`、`BrandFlag: dynasty`、`user-agent: okhttp/4.12.0`
- 外层：`{"request": "<WBSK信封>"}`，响应 `{"response": "<WBSK信封>"}`（双层白盒 AES-256 + nibble 变换）
- 外层明文字段：`encryData`（内层 AES-128-CBC 零 IV 大写 HEX）、`sign`（sha1Mixed）、`checkcode`（对当前 payload 紧凑 JSON 取 sha256）、`reqTimestamp`、`identifier`、`imeiMD5` 等
- 登录内层密钥 `MD5(MD5(password))`；登录后内容密钥 `MD5(encryToken)`、签名密钥 `MD5(signToken)`
- 端点：
  - `/app/auth/login`、`/app/auth/getAllListByUserId`
  - `/vehicleInfo/vehicle/vehicleRealTimeRequest` → `...Result`
  - `/vehicle/vehicleswitch/verifyControlPassword`
  - `/control/rc/remoteControl`（结果轮询暂用 `/control/rc/remoteControlResult`，待真机确认）
- `commandType`：`LOCKDOOR` / `OPENDOOR` / `OPENTRUNK` / `CLOSETRUNK` / `OPENAIR` / `CLOSEAIR` / `FINDCAR` / `FLASHLIGHTNOWHISTLE` / `CLOSEWINDOW` / `OPENWINDOW` / `VENTILATIONHEATING` / `BATTERYHEAT`

## 本地 API 命令表（与 exe 一致）

| id | 功能 | id | 功能 |
|---|---|---|---|
| ssck / ssck1 | 实时车况 | sdcm / jscm | 锁车 / 解锁 |
| znpd / znpds | 智能锁/解锁 | jssd | 解锁上电 |
| ktgb / ktdk9 | 熄火 / 开空调(25℃) | hbxk / hbxg | 开 / 关后备箱 |
| sdmd / clsd | 双闪鸣笛 / 双闪 | cctq / gbcc | 降窗透气 / 关全车车窗 |
| ztfk / ztfg | 主驾通风 开/关 | zjrk / zjrg | 主驾加热 开/关 |
| ftfk / ftfg | 副驾通风 开/关 | fjrk / fjrg | 副驾加热 开/关 |
| yycd / yygb | 预约充电 开/关（未实现） | cxwz / cxwz1 / gps | 位置/轨迹（未实现） |
| jszk / jsyk / jlxc / jsxc | 行程相关（未实现） | | |

`sign` 校验：`sign_mode=any` 时接受 `md5(pin)`、`md5(pin+id)`、`md5(id+pin)`、`md5("id&pin")` 等推导，也接受直接传 `commandPwd`；`sign_mode=off` 关闭校验。
**APK 实际用的公式未确认**，抓一次包（`/byd?id=ssck&sign=...`）后把 `sign_key`/公式固定即可。

## 待校准项（需要真机 + 抓包）

1. 车控内层字段：当前按 exe 内字符串（`asyncControl/autoType/commandPwd/commandType/controlParamsMap/deviceName`…）与海外实现拼装，服务器是否接受需实测。
2. 车控结果轮询端点：暂用 `/control/rc/remoteControlResult`。
3. 座椅/空调/降窗参数：字段名取自 exe 字面量（座椅 13 个字段、`mainSettingTemp/copilotSettingTemp/cycleMode/remoteMode/timeSpan`、`downWindowsYh/downWindowsZh`），档位值待验证。
4. 预约充电（`/control/smartCharge/*`）、位置（`/vehicleInfo/gps/locationRequestService`）、行程（`/tripReport/*`）、签到（`/club/sea/commonUc/activity/sign/signIn`）。
5. APK 侧 `sign` 算法与返回 JSON 结构（当前返回 `{"code":200,"msg":"ok","data":...}`）。

## 鉴权方式（v1.0.1 起）

- APK 不再让用户填控车密码；`bydkz.ini` 的 `[server] sign_key` 为一个 32 位随机令牌，`sign_mode=raw`。
- 部署时把令牌同时写入服务器 `bydkz.ini` 与 APK 构建参数 `bydkz.token`（`gradle.properties`），APK 以 `sign=<令牌>` 调接口。
- 比亚迪控车密码 `pin` 只存在于服务器 `bydkz.ini`，不再出现在 APK / URL 中。
