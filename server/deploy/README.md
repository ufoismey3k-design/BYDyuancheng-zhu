# 部署到 Linux 主机（zhu.gd）

纯 Python 标准库，无第三方依赖；Python 3.8+ 即可（3.10+ 最佳）。

## 目录

```
bydkz/            代码
bydkz.ini         配置（含账号密码/PIN，权限 600）
deploy/
  install.sh      一键安装（拷代码 → 自检 → systemd 开机自启）
  bydkz.service   systemd 单元
  Caddyfile       反代 + 自动 HTTPS（推荐）
  nginx.conf.example
```

## 步骤

1. 上传整个 `bydkz/` 目录到主机（如 `/tmp/bydkz`）。
2. `sudo bash /tmp/bydkz/deploy/install.sh`（默认装到 `/opt/bydkz`）。
3. 域名 `api.zhu.gd` 加 A 记录指向主机公网 IP；安全组/防火墙放行 80、443。
4. 装 Caddy：`apt install -y caddy`，把 `deploy/Caddyfile` 放到 `/etc/caddy/Caddyfile` 后 `systemctl reload caddy`。
5. 手机 Bydkz：API 接口选 `https://`，地址填 `api.zhu.gd`，控车密码填 6 位 PIN。

## 自测

```bash
curl -s http://127.0.0.1:8889/ping
curl -s "https://api.zhu.gd/byd?id=ssck&sign=<sign>"   # sign 公式待定，可先临时 sign_mode=off
```

## 运维

- 日志：`journalctl -u bydkz -f`；访问日志在 `/opt/bydkz/bydkz_access.log`
- 配置改动：编辑 `/opt/bydkz/bydkz.ini` 后 `systemctl restart bydkz`
- 更新代码：重新上传后重跑 install.sh

## 安全提醒

- 上公网后务必把 `bydkz.ini` 的 `sign_mode` 从 `any` 改成固定校验（等抓到 APK 的 sign 公式后改代码写死），否则拿到 URL 即可控车。
- `host` 建议保持 `127.0.0.1`，只经反代对外；不要把 8889 直接暴露公网。
