"""部署期密钥保险箱：把账号/密码/控车 PIN 加密成 secrets.enc，明文不落盘。

格式: BYKZ1.<base64(salt16 + iv16 + ciphertext + hmac32)>
算法: PBKDF2-HMAC-SHA256(master, salt) -> 32B AES-256 key + 16B MAC key；
      AES-256-CBC(PKCS7) + HMAC-SHA256(iv||ct) 完整性校验。
主密钥来源（按优先级）：环境变量 BYDKZ_MASTER_KEY，或 secrets.enc 同目录的 master.key 文件（0600）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os

from .aes import aes_cbc_decrypt, aes_cbc_encrypt

MAGIC = "BYKZ1"
ITERATIONS = 120_000


def _derive(master: str, salt: bytes) -> tuple[bytes, bytes]:
    dk = hashlib.pbkdf2_hmac("sha256", master.encode("utf-8"), salt, ITERATIONS, dklen=48)
    return dk[:32], dk[32:48]


def encrypt_dict(obj: dict, master: str) -> str:
    salt = os.urandom(16)
    iv = os.urandom(16)
    enc_key, mac_key = _derive(master, salt)
    ct = aes_cbc_encrypt(json.dumps(obj, ensure_ascii=False).encode("utf-8"), enc_key, iv)
    tag = hmac.new(mac_key, iv + ct, hashlib.sha256).digest()
    return MAGIC + "." + base64.b64encode(salt + iv + ct + tag).decode("ascii")


def decrypt_dict(blob: str, master: str) -> dict:
    blob = blob.strip()
    if not blob.startswith(MAGIC + "."):
        raise ValueError("secrets 文件格式不正确")
    raw = base64.b64decode(blob[len(MAGIC) + 1:])
    if len(raw) < 16 + 16 + 16 + 32:
        raise ValueError("secrets 文件过短")
    salt, iv, ct, tag = raw[:16], raw[16:32], raw[32:-32], raw[-32:]
    enc_key, mac_key = _derive(master, salt)
    want = hmac.new(mac_key, iv + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, want):
        raise ValueError("主密钥不正确或 secrets 文件被篡改")
    plain = aes_cbc_decrypt(ct, enc_key, iv)
    return json.loads(plain.decode("utf-8"))


def read_master(base_dir: str) -> str | None:
    env = os.environ.get("BYDKZ_MASTER_KEY")
    if env:
        return env
    key_file = os.path.join(base_dir, "master.key")
    if os.path.isfile(key_file):
        try:
            with open(key_file, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return None
    return None
