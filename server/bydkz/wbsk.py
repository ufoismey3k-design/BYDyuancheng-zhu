"""WBSK 白盒 AES 信封（比亚迪 CN 版 App 外层加密）的纯 Python 实现。

移植自 BYD-re/wbsk.js（社区逆向成果），并与「比亚迪APP控制」exe 内嵌的 JS 脚本密钥一致。
流程：
  明文 --nibble 变换--> 内层 WBC-AES 加密 --base64--> 与内层 IV 拼接
       --nibble 变换--> 外层 WBC-AES 加密 --nibble 变换--> base64
解密为逆过程。所有表与密钥均为静态常量。
"""

from __future__ import annotations

import base64

from .wbsk_tables import TABLES


def _byte_table(name: str) -> bytes:
    raw = base64.b64decode(TABLES[name])
    if len(raw) != 256:
        raise ValueError(f"table {name} size {len(raw)}")
    return raw


def _u32_table(name: str) -> list[int]:
    raw = base64.b64decode(TABLES[name])
    return [int.from_bytes(raw[i * 4:i * 4 + 4], "little") for i in range(256)]


ENC_INIT_XOR = _byte_table("encInitXor")
ENC_ROUND_XOR = _byte_table("encRoundXor")
ENC_SBOX = _byte_table("encSbox")
ENC_FINAL_XOR = _byte_table("encFinalXor")
ENC_TE0 = _u32_table("encTe0")
ENC_TE1 = _u32_table("encTe1")
ENC_TE2 = _u32_table("encTe2")
ENC_TE3 = _u32_table("encTe3")

DEC_INIT_XOR = _byte_table("decInitXor")
DEC_ROUND_XOR = _byte_table("decRoundXor")
DEC_INV_SBOX = _byte_table("decInvSbox")
DEC_FINAL_XOR = _byte_table("decFinalXor")
DEC_TD0 = _u32_table("decTd0")
DEC_TD1 = _u32_table("decTd1")
DEC_TD2 = _u32_table("decTd2")
DEC_TD3 = _u32_table("decTd3")

# 静态密钥（与设备绑定而非按会话生成），与 exe 内嵌脚本 WBSK_KEYS 一致
WBSK_KEYS = {
    "outer_encrypt_key": "4dca015d9f0488cdea45e890de3b9c4d16c9f82e1082e295c8312d34da7214b805bdec33d8473ab04c84a51eebee4fd5efee21ed403a159a083dbb2854c92719d8f24dd3002ce675c4b930fd5f410ebe56d9594532f9c109b7f2dc58eebd83a83cc948fd3dc0b696add8b06d19efa7c8c04d17f60d144d943e21ef4add5af566ef14241de9c3bb03cf9b9d3c5d042caa1fcdf222e02ba7cf577cc70375d0b4e7e3340278e56ddee1a180451b3a04f25fe34f0d1f05ec426b0de801e7d7382ecf2c3ab7be923c2d5ff0c33eaa4c45c71b258045f68bd7ad0f594ff86785611f67f30da78dfa9b427f04d625a2c61e2db62e1fe7d4",
    "outer_decrypt_key": "72ca0163b22e2973656a67ac1ae1490a61133824a0cd235bcfcd6032dba79d3ca51b1c4d1b03068566ff084645dcc9e6e8a28b39c71e72dec3fe4074109a84f5564d3f43f4854fb634bf633dabe218a5b73470dff70b07161b76c74d92bffa15bcb7fa4fc448a0fe83b62c9dd97f36d1d1d7613028041bb1dd328397bbf8c8bf6f81321f5e2d4982761a375bded52a1de198169839fabad771bc677b57f806c1ca385f43627e9a5081c43d7c9d9fa86e7e78cc0a8050a2420a76c842abbe93eb38f2487bdf93087cd24097a16539da2f86feb693432daf8f0618cbf97ffea3a762b7b91050f8634a8d3ceb25ea7d2b3264a77337",
    "inner_encrypt_key": "9fca018f72712b15e23c275ea5e06a92d8b98404cf0bf960955596ff47dd2adf8f9e0c3ca1363e8be88cb6fced211933e5c3484c20c7bc3ae1eb8541027fef4a20b2f302d93582f7f4349fef05c16d389956ae9f2a7aea278fd5232229e38caca017ffbaf5138d2cadbca917b4694fb2882a64809c095387b7353608ca3a17913e5863770465986995c684ea7db01e0c35c69fd169a8e14ec5123beb5b8dad6e1c5198f34ed1c44d5f9b15035673df5953e5e42351f58052c1483fa4cf93c646a396081355a46d5a7e0ce30d54049802829cd78c1a77c7db8f74acb244b73c5147f161ee25bd702112cec97c339a6b3314527d12",
    "inner_decrypt_key": "71ca0160b689febe1c11e07bc8f8cec81decf71b6c3e0be299a35211888c2fb177958e57a6e971d0a874ecb50991786faf3a34b178f13a668bd14b81a82d3f799f6f0c8bd002406c8b6fdd54b3bb30c0c7d27c906dba87decde28717a0874abacf41755646b4a2c06854615ab00ae53136cbea3302b047659e7a42f792a7369fc130d8ffdc114a7a2cf2fa669b9b337905ff58fe3cc40b9b1edf37ebe50d36b3416abbd32837895b8ea1f22b9eab35efd791d9153208630297b8b953a9ca33265854c33959979b9eb1d049326986851170f4b51d151f43a30c6298a8c03503477336b2000c49746181ca30eabded6d3088b7f615",
    "outer_encrypt_iv": "91339992399838993130933138923692",
    "outer_decrypt_iv": "54cc5558c551c155c4c05cc4c158ca58",
    "inner_encrypt_iv": "a8bb9ab895ba95363a81b1949da68184",
}

_NIBBLE_ENCODE = [0x0, 0x8, 0x4, 0xC, 0x1, 0x9, 0x5, 0xD, 0x2, 0xA, 0x6, 0xE, 0x3, 0xB, 0x7, 0xF]
_NIBBLE_DECODE = [0x0, 0x4, 0x8, 0xC, 0x2, 0x6, 0xA, 0xE, 0x1, 0x5, 0x9, 0xD, 0x3, 0x7, 0xB, 0xF]
_MYSTERY_ENCODE = [_NIBBLE_ENCODE[_NIBBLE_ENCODE[n ^ 8]] for n in range(16)]
_DOUBLE_ENCODE = [_NIBBLE_ENCODE[_NIBBLE_ENCODE[n]] for n in range(16)]


def prot_xor(table: bytes, a: int, b: int) -> int:
    hi = table[((a >> 4) << 4) ^ (b >> 4)] & 0xF0
    lo = (table[((a & 0xF) << 4) ^ (b & 0xF)] >> 4) & 0x0F
    return hi | lo


def parse_wbc_key(hex_str: str) -> dict:
    raw = bytes.fromhex(hex_str)
    mode = raw[0] ^ raw[3]
    key_data = bytes(raw[i] ^ raw[i % 3] for i in range(4, len(raw)))
    size_map = {0: 0x80, 1: 0x80, 2: 0xC0, 3: 0xC0, 4: 0x80, 5: 0x80, 6: 0x40, 7: 0x40,
                8: 0xC0, 9: 0xC0, 0xA: 0x80, 0xB: 0x80, 0xC: 0x80, 0xD: 0x80,
                0xE: 0xC0, 0xF: 0xC0, 0x10: 0x100, 0x11: 0x100, 0x12: 0x40, 0x13: 0x40,
                0x14: 0xC0, 0x15: 0xC0, 0x16: 0x80, 0x17: 0x80}
    if mode not in size_map:
        raise ValueError(f"Unknown WBC mode: {mode:#x}")
    size_bits = size_map[mode]
    return {
        "key_data": key_data,
        "num_rounds": (size_bits >> 5) + 6,
        "is_decrypt": mode & 1,
        "block_size": 8 if mode in (6, 7, 0x12, 0x13) else 16,
    }


def _splat32(v: int) -> tuple[int, int, int, int]:
    return (v >> 24) & 0xFF, (v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF


def wbc_encrypt_block(inp: bytes, key_data: bytes, num_rounds: int) -> bytes:
    state = [prot_xor(ENC_INIT_XOR, inp[i], key_data[i]) for i in range(16)]
    for r in range(1, num_rounds):
        temp1 = [0] * 16
        temp2 = [0] * 16
        for c in range(4):
            temp1[c * 4:c * 4 + 4] = _splat32(ENC_TE0[state[c * 4]])
        for c, idx in enumerate((5, 9, 13, 1)):
            temp2[c * 4:c * 4 + 4] = _splat32(ENC_TE1[state[idx]])
        temp1 = [prot_xor(ENC_ROUND_XOR, temp1[i], temp2[i]) for i in range(16)]
        for c, idx in enumerate((10, 14, 2, 6)):
            temp2[c * 4:c * 4 + 4] = _splat32(ENC_TE2[state[idx]])
        temp1 = [prot_xor(ENC_ROUND_XOR, temp1[i], temp2[i]) for i in range(16)]
        for c, idx in enumerate((15, 3, 7, 11)):
            temp2[c * 4:c * 4 + 4] = _splat32(ENC_TE3[state[idx]])
        temp1 = [prot_xor(ENC_ROUND_XOR, temp1[i], temp2[i]) for i in range(16)]
        rk = r * 16
        state = [prot_xor(ENC_ROUND_XOR, temp1[i], key_data[rk + i]) for i in range(16)]
    sr = (0, 5, 10, 15, 4, 9, 14, 3, 8, 13, 2, 7, 12, 1, 6, 11)
    temp1 = [ENC_SBOX[state[sr[i]]] for i in range(16)]
    frk = num_rounds * 16
    return bytes(prot_xor(ENC_FINAL_XOR, temp1[i], key_data[frk + i]) for i in range(16))


def wbc_decrypt_block(inp: bytes, key_data: bytes, num_rounds: int) -> bytes:
    state = [prot_xor(DEC_INIT_XOR, inp[i], key_data[i]) for i in range(16)]
    for r in range(1, num_rounds):
        temp1 = [0] * 16
        temp2 = [0] * 16
        for c in range(4):
            temp1[c * 4:c * 4 + 4] = _splat32(DEC_TD0[state[c * 4]])
        for c, idx in enumerate((13, 1, 5, 9)):
            temp2[c * 4:c * 4 + 4] = _splat32(DEC_TD1[state[idx]])
        temp1 = [prot_xor(DEC_ROUND_XOR, temp1[i], temp2[i]) for i in range(16)]
        for c, idx in enumerate((10, 14, 2, 6)):
            temp2[c * 4:c * 4 + 4] = _splat32(DEC_TD2[state[idx]])
        temp1 = [prot_xor(DEC_ROUND_XOR, temp1[i], temp2[i]) for i in range(16)]
        for c, idx in enumerate((7, 11, 15, 3)):
            temp2[c * 4:c * 4 + 4] = _splat32(DEC_TD3[state[idx]])
        temp1 = [prot_xor(DEC_ROUND_XOR, temp1[i], temp2[i]) for i in range(16)]
        rk = r * 16
        state = [prot_xor(DEC_ROUND_XOR, temp1[i], key_data[rk + i]) for i in range(16)]
    inv_sr = (0, 13, 10, 7, 4, 1, 14, 11, 8, 5, 2, 15, 12, 9, 6, 3)
    temp1 = [DEC_INV_SBOX[state[inv_sr[i]]] for i in range(16)]
    frk = num_rounds * 16
    return bytes(prot_xor(DEC_FINAL_XOR, temp1[i], key_data[frk + i]) for i in range(16))


def wbc_encrypt_cbc(plain: bytes, key_data: bytes, num_rounds: int, iv: bytes) -> bytes:
    out = bytearray()
    prev = iv
    for b in range(0, len(plain), 16):
        block = bytes(plain[b + i] ^ prev[i] for i in range(16))
        enc = wbc_encrypt_block(block, key_data, num_rounds)
        out += enc
        prev = enc
    return bytes(out)


def wbc_decrypt_cbc(cipher: bytes, key_data: bytes, num_rounds: int, iv: bytes) -> bytes:
    out = bytearray()
    prev = iv
    for b in range(0, len(cipher), 16):
        block = cipher[b:b + 16]
        dec = wbc_decrypt_block(block, key_data, num_rounds)
        out += bytes(dec[i] ^ prev[i] for i in range(16))
        prev = block
    return bytes(out)


def nibble_encode(buf: bytes) -> bytes:
    return bytes((_NIBBLE_ENCODE[b >> 4] << 4) | _NIBBLE_ENCODE[b & 0xF] for b in buf)


def nibble_decode(buf: bytes) -> bytes:
    return bytes((_NIBBLE_DECODE[b >> 4] << 4) | _NIBBLE_DECODE[b & 0xF] for b in buf)


def wbc_input_encode(buf: bytes) -> bytes:
    return bytes((_MYSTERY_ENCODE[b >> 4] << 4) | _MYSTERY_ENCODE[b & 0xF] for b in buf)


def wbc_output_decode(buf: bytes) -> bytes:
    return bytes((_DOUBLE_ENCODE[b >> 4] << 4) | _DOUBLE_ENCODE[b & 0xF] for b in buf)


def _strip_pkcs7(buf: bytes) -> bytes:
    if not buf:
        return buf
    pad = buf[-1]
    if pad < 1 or pad > 16:
        return buf
    if any(b != pad for b in buf[-pad:]):
        return buf
    return buf[:-pad]


def _add_wbc_pkcs7(buf: bytes, block_size: int = 16) -> bytes:
    rem = len(buf) % block_size
    pad_n = block_size if rem == 0 else block_size - rem
    pad_byte = (_MYSTERY_ENCODE[pad_n >> 4] << 4) | _MYSTERY_ENCODE[pad_n & 0xF]
    return buf + bytes([pad_byte]) * pad_n


def encrypt_envelope(plaintext: str) -> str:
    """把明文 JSON 字符串封装成 WBSK 信封（base64）。"""
    plain = plaintext.encode("utf-8")
    inner_padded = _add_wbc_pkcs7(wbc_input_encode(plain))
    inner_key = parse_wbc_key(WBSK_KEYS["inner_encrypt_key"])
    inner_iv = bytes.fromhex(WBSK_KEYS["inner_encrypt_iv"])
    inner_encrypted = wbc_encrypt_cbc(inner_padded, inner_key["key_data"], inner_key["num_rounds"], inner_iv)
    inner_b64 = base64.b64encode(wbc_output_decode(inner_encrypted))
    outer_plain = inner_b64 + wbc_output_decode(inner_iv)
    outer_mystery = _add_wbc_pkcs7(wbc_input_encode(outer_plain))
    outer_key = parse_wbc_key(WBSK_KEYS["outer_encrypt_key"])
    outer_iv = bytes.fromhex(WBSK_KEYS["outer_encrypt_iv"])
    outer_encrypted = wbc_encrypt_cbc(outer_mystery, outer_key["key_data"], outer_key["num_rounds"], outer_iv)
    return base64.b64encode(wbc_output_decode(outer_encrypted)).decode("ascii")


def decrypt_envelope(b64_str: str) -> str:
    """解密服务端返回的 WBSK 信封，返回明文 JSON 字符串。"""
    raw = base64.b64decode(b64_str)
    outer_encoded = nibble_encode(raw) + bytes(256)
    outer_key = parse_wbc_key(WBSK_KEYS["outer_decrypt_key"])
    outer_iv = bytes.fromhex(WBSK_KEYS["outer_decrypt_iv"])
    outer_decrypted = wbc_decrypt_cbc(outer_encoded, outer_key["key_data"], outer_key["num_rounds"], outer_iv)
    outer_content = _strip_pkcs7(nibble_decode(outer_decrypted[:len(raw)]))
    content_len = len(outer_content)
    inner_b64 = outer_content[:content_len - 16].decode("latin1")
    inner_iv = outer_decrypted[content_len - 16:content_len]
    inner_raw = base64.b64decode(inner_b64)
    inner_encoded = nibble_encode(inner_raw) + bytes(256)
    inner_key = parse_wbc_key(WBSK_KEYS["inner_decrypt_key"])
    inner_decrypted = wbc_decrypt_cbc(inner_encoded, inner_key["key_data"], inner_key["num_rounds"], inner_iv)
    inner_content = _strip_pkcs7(nibble_decode(inner_decrypted[:len(inner_raw)]))
    return inner_content.decode("utf-8")
