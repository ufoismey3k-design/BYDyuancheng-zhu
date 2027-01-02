#!/usr/bin/env bash
# bydkz 一键部署（Linux）
# 用法: sudo bash deploy/install.sh [安装目录，默认 /opt/bydkz]
#
# 部署时会向车主询问三样敏感信息（不回显、不落明文）：
#   1) 比亚迪 App 登录手机号
#   2) 登录密码
#   3) 6 位控车密码（PIN）
# 然后生成随机 API 令牌，把三样信息用 PBKDF2 + AES-256-CBC + HMAC 加密写入 secrets.enc，
# 主密钥写入 master.key（0600）。bydkz.ini 里不再有任何明文账号/密码/PIN。
# 非交互部署可用环境变量：BYD_PHONE / BYD_PASSWORD / BYD_PIN / BYD_AMAP_KEY（可选）
set -euo pipefail
DEST="${1:-/opt/bydkz}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"

echo "[1/5] 检查 python3"
command -v python3 >/dev/null || { echo "缺少 python3，请先安装 (apt install -y python3)"; exit 1; }
python3 - <<'PY'
import sys
assert sys.version_info >= (3, 8), "需要 Python 3.8+"
print("python", sys.version.split()[0])
PY

echo "[2/5] 收集车主信息（仅用于加密保存，不写入 ini 明文）"
PHONE="${BYD_PHONE:-}"
PASSWORD="${BYD_PASSWORD:-}"
PIN="${BYD_PIN:-}"
if [ -z "$PHONE" ]; then read -r -p "比亚迪 App 登录手机号: " PHONE; fi
if [ -z "$PASSWORD" ]; then read -r -s -p "登录密码（不回显）: " PASSWORD; echo; fi
if [ -z "$PIN" ]; then read -r -s -p "6 位控车密码 PIN（不回显）: " PIN; echo; fi
if [ -z "$PHONE" ] || [ -z "$PASSWORD" ] || [ -z "$PIN" ]; then echo "三项都不能为空"; exit 1; fi

# 可选：高德 Web服务 key（定位页显示高德地图+中文地址；不填则用免 key 的简易地图）
AMAP_KEY="${BYD_AMAP_KEY:-}"
if [ -z "$AMAP_KEY" ]; then
  read -r -p "高德 Web服务 key（可回车跳过；之后可用 python3 -m bydkz.cli amap <key> 补填）: " AMAP_KEY || true
fi

echo "[3/5] 拷贝代码到 $DEST 并生成加密配置"
mkdir -p "$DEST"
cp -r "$SRC/bydkz" "$DEST/"
rm -rf "$DEST/bydkz/__pycache__"
BYD_PHONE="$PHONE" BYD_PASSWORD="$PASSWORD" BYD_PIN="$PIN" BYD_AMAP_KEY="$AMAP_KEY" DEST="$DEST" python3 - <<'PY'
import os, secrets, sys
dest = os.environ["DEST"]
sys.path.insert(0, dest)
from bydkz.secrets_vault import encrypt_dict

phone = os.environ["BYD_PHONE"]; password = os.environ["BYD_PASSWORD"]; pin = os.environ["BYD_PIN"]
amap_key = os.environ.get("BYD_AMAP_KEY", "").strip()
master = secrets.token_hex(24)
blob = encrypt_dict({"phone": phone, "password": password, "pin": pin}, master)
token = secrets.token_hex(16).upper()

with open(os.path.join(dest, "secrets.enc"), "w", encoding="utf-8") as f:
    f.write(blob + "\n")
with open(os.path.join(dest, "master.key"), "w", encoding="utf-8") as f:
    f.write(master + "\n")

ini = f"""[byd]
# 账号/密码/控车密码不在此文件里：已加密保存在 secrets.enc（主密钥 master.key）
vin =
target_brand = 2
is_owner = 0
autotype = 宋PLUS EV
# 设备指纹：每次安装随机生成唯一值（不要沿用原版 exe 的默认 MI 15 ULTRA 指纹，容易被风控）
devicename = XIAOMI 15
imei_md5 = {secrets.token_hex(16).upper()}
imei = 86{''.join(str(secrets.randbelow(10)) for _ in range(13))}
mac = 00:00:00:00:00:00
model = XIAOMI
mod = Xiaomi
mobile_brand = XIAOMI
mobile_model = XIAOMI 15
sdk = 35
os_version = 35
network_operator = 无

[server]
host = 127.0.0.1
port = 8889
# hmac = 请求签名(推荐，令牌不在网上传输)；raw/any/md5 仅兼容旧版
sign_mode = hmac
sign_key = {token}
allow_raw = 0
# 危险指令(解锁/锁车/后备箱/空调/降窗等)必须先调用 id=arm，窗口秒数
arm_seconds = 120
# 可选：仅允许这些来源 IP，逗号分隔；留空不限
allowed_ips =
# 可选：高德开放平台「Web服务」key（定位页地图+地址）；留空则用免 key 简易地图
amap_key = {amap_key}
# 轨迹记录器（默认开启）：行驶中每 track_moving 秒定位一次；停车后降频到 track_parked 秒；
# 停稳 track_park_after 秒后休眠（不再请求，等打开轨迹页/车况/控车唤醒）；track_daily_max 为每日请求上限
track_enabled = 1
track_moving = 30
track_parked = 300
track_park_after = 1800
track_wake_window = 600
track_daily_max = 800
# 轨迹保留天数（默认 365）：超过后不自动删除，等用户选择 保留/导出/丢弃
track_keep_days = 365
# 对外访问地址（可选，cli web 打印远程轨迹页链接用，如 http://你的IP:8889）
public_url =
# Web 面板默认关闭（安全）：等域名 HTTPS 反代就绪后，执行
#   python3 -m bydkz.cli admin <密码> && python3 -m bydkz.cli panel on && systemctl restart bydkz
panel_enabled = 0
# 是否允许非 HTTPS 远程访问面板（默认 0：仅本机 SSH 隧道或 HTTPS 反代可访问）
panel_allow_http = 0
"""
with open(os.path.join(dest, "bydkz.ini"), "w", encoding="utf-8") as f:
    f.write(ini)
print("API_TOKEN=" + token)
PY
chown -R root:root "$DEST"
chmod 700 "$DEST"
chmod 600 "$DEST/bydkz.ini" "$DEST/secrets.enc" "$DEST/master.key"

echo "[4/5] 自检（解密 + 导入）"
cd "$DEST"
python3 - <<'PY'
import sys
sys.path.insert(0, ".")
from bydkz.cli import load_config
cfg, sopts = load_config()
assert cfg.username and cfg.password and cfg.pin, "secrets.enc 解密失败"
print("配置 OK: phone=%s*** pin=%d位 sign_mode=%s host=%s:%s" % (cfg.username[:3], len(cfg.pin), sopts["sign_mode"], sopts["host"], sopts["port"]))
PY

echo "[5/5] 安装 systemd 服务"
install -m 644 "$SRC/deploy/bydkz.service" /etc/systemd/system/bydkz.service
sed -i "s|^WorkingDirectory=.*|WorkingDirectory=$DEST|; s|^Environment=BYDKZ_INI=.*|Environment=BYDKZ_INI=$DEST/bydkz.ini|" /etc/systemd/system/bydkz.service
systemctl daemon-reload
systemctl enable --now bydkz
sleep 1
systemctl --no-pager --full status bydkz | head -10
echo
echo "本机自测: curl -s http://127.0.0.1:8889/ping"
echo "记住上面打印的 API_TOKEN：构建 APK 时用 -Pbydkz.token=<API_TOKEN>（不要提交到 git）"
echo "定位页高德 key 可随时补填/更换: cd $DEST && python3 -m bydkz.cli amap <高德Web服务key> && systemctl restart bydkz"
