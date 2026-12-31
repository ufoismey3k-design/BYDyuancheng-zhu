"""签名/校验相关的小工具（与 BYD App 行为对齐）。"""

from __future__ import annotations

import hashlib
import json


def md5_hex(value: str) -> str:
    """大写 MD5 HEX。"""
    return hashlib.md5(value.encode("utf-8")).hexdigest().upper()


def pwd_login_key(password: str) -> str:
    """登录内层 AES 密钥：MD5(MD5(password))。"""
    return md5_hex(md5_hex(password))


def sha1_mixed(value: str) -> str:
    """sha1 后偶数位大写、奇数位小写，并丢弃偶数位上出现的 '0'。"""
    digest = hashlib.sha1(value.encode("utf-8")).digest()
    mixed = "".join(
        (f"{b:02x}".upper() if i % 2 == 0 else f"{b:02x}".lower())
        for i, b in enumerate(digest)
    )
    return "".join(ch for i, ch in enumerate(mixed) if not (ch == "0" and i % 2 == 0))


def _js_str(value) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def build_sign_string(fields: dict, password: str) -> str:
    keys = sorted(fields.keys())
    joined = "&".join(f"{k}={_js_str(fields[k])}" for k in keys)
    return f"{joined}&password={password}"


def compute_cn_checkcode(payload: dict) -> str:
    """CN 版 checkcode：对当前 payload 的紧凑 JSON 取 sha256 小写 hex。"""
    return hashlib.sha256(compact_json(payload).encode("utf-8")).hexdigest()


def compact_json(obj) -> str:
    """等价于 JS 的 JSON.stringify（紧凑、不转义中文）。"""
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
