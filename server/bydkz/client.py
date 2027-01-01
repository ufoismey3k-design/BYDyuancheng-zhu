"""比亚迪云端 API 客户端（CN 版：dilinksuperappserver-cn.byd.auto，WBSK 信封）。

仅依赖标准库。协议细节来自：
  - 公开逆向项目 BYD-re（client.js / wbsk.js）
  - 「比亚迪APP控制 v2.1.6_RC.exe」脱壳后的字符串与内嵌 JS
"""

from __future__ import annotations

import http.cookiejar
import json
import secrets
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from . import wbsk
from .aes import aes_decrypt_hex, aes_encrypt_hex
from .crypto import build_sign_string, compact_json, compute_cn_checkcode, md5_hex, pwd_login_key, sha1_mixed

BASE_URL = "https://dilinksuperappserver-cn.byd.auto"
USER_AGENT = "okhttp/4.12.0"

# ---- 端点（CN） ----
EP_LOGIN = "/app/auth/login"
EP_VEHICLE_LIST = "/app/auth/getAllListByUserId"
EP_RT_REQUEST = "/vehicleInfo/vehicle/vehicleRealTimeRequest"
EP_RT_RESULT = "/vehicleInfo/vehicle/vehicleRealTimeResult"
EP_GPS_REQUEST = "/vehicleInfo/gps/locationRequestService"
EP_TRIP_LIST = "/tripReport/list"
EP_GPS_INFO = "/control/getGpsInfo"
EP_GPS_INFO_RESULT = "/control/getGpsInfoResult"
EP_VERIFY_PWD = "/vehicle/vehicleswitch/verifyControlPassword"
EP_REMOTE_CONTROL = "/control/rc/remoteControl"
EP_REMOTE_RESULT = "/control/rc/remoteControlResult"

# 远程控制命令（commandType）
CMD_LOCK = "LOCKDOOR"
CMD_UNLOCK = "OPENDOOR"
CMD_OPEN_TRUNK = "OPENTRUNK"
CMD_CLOSE_TRUNK = "CLOSETRUNK"
CMD_START_CLIMATE = "OPENAIR"
CMD_STOP_CLIMATE = "CLOSEAIR"
CMD_FIND_CAR = "FINDCAR"
CMD_FLASH = "FLASHLIGHTNOWHISTLE"
CMD_CLOSE_WINDOWS = "CLOSEWINDOW"
CMD_OPEN_WINDOWS = "OPENWINDOW"
CMD_SEAT = "VENTILATIONHEATING"
CMD_BATTERY_HEAT = "BATTERYHEAT"


class BydError(Exception):
    def __init__(self, message: str, code: str = "", data=None):
        super().__init__(message)
        self.code = str(code)
        self.data = data


@dataclass
class BydConfig:
    username: str = ""
    password: str = ""
    pin: str = ""  # 6 位控车密码（明文），用于派生 commandPwd
    # 设备/客户端伪装字段（可随机生成，避免被风控）
    imei_md5: str = field(default_factory=lambda: secrets.token_hex(16).upper())
    imei: str = field(default_factory=lambda: secrets.token_hex(8).upper())
    mac: str = "00:00:00:00:00:00"
    model: str = "XIAOMI"
    sdk: str = "35"
    mod: str = "Xiaomi"
    ostype: str = "and"
    mobile_brand: str = "XIAOMI"
    mobile_model: str = "POCO F1"
    os_version: str = "35"
    device_type: str = "0"
    soft_type: str = "0"
    network_type: str = "wifi"
    network_operator: str = "无"
    tbox_version: str = "3"
    app_channel: str = "99"
    cn_app_inner_version: str = "511"
    cn_app_version: str = "9.10.2"
    target_brand: str = "2"  # 1 王朝 / 2 海洋 / 3 腾势 / 4 仰望 / 5 方程豹
    is_owner: bool = True  # 账号是否为车主；授权账号(非车主)需为 False，identifierType 用 1
    auto_type: str = "宋PLUS EV"  # 车系名（exe 配置 autotype），车控请求的 autoType 字段
    device_name: str = ""  # 设备名（exe 配置 devicename），留空用 brand+model
    vehicle_brand: str = "1"
    timeout: int = 20
    verify_ssl: bool = True


def _now_ms() -> str:
    return str(int(time.time() * 1000))


class BydClient:
    def __init__(self, config: BydConfig, session: dict | None = None):
        self.cfg = config
        self.session = session or {}
        self.cookies = http.cookiejar.CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(self.cookies)]
        if not config.verify_ssl:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        self._opener = urllib.request.build_opener(*handlers)

    # ------------------------------------------------------------------ HTTP
    def _post(self, endpoint: str, outer: dict) -> dict:
        if "checkcode" not in outer:
            self._add_cn_device_fields(outer)
        envelope = wbsk.encrypt_envelope(compact_json(outer))
        body = compact_json({"request": envelope}).encode("utf-8")
        headers = {
            "accept-encoding": "identity",
            "content-type": "application/json; charset=UTF-8",
            "user-agent": USER_AGENT,
            "version": self.cfg.cn_app_inner_version,
            "platform": "ANDROID",
            "BrandFlag": "dynasty",
        }
        req = urllib.request.Request(BASE_URL + endpoint, data=body, headers=headers, method="POST")
        try:
            with self._opener.open(req, timeout=self.cfg.timeout) as resp:
                text = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raise BydError(f"HTTP {exc.code} {endpoint}: {exc.read()[:200]!r}") from exc
        except urllib.error.URLError as exc:
            raise BydError(f"网络错误 {endpoint}: {exc}") from exc

        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise BydError(f"{endpoint} 返回非 JSON: {text[:200]}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("response"), str):
            raise BydError(f"{endpoint} 缺少 response 字段: {text[:200]}")
        plain = wbsk.decrypt_envelope(payload["response"].strip())
        try:
            return json.loads(plain)
        except ValueError as exc:
            raise BydError(f"{endpoint} 外层明文非 JSON: {plain[:200]}") from exc

    # ------------------------------------------------------------- 报文构造
    def _device_fields(self) -> dict:
        return {
            "ostype": self.cfg.ostype,
            "imei": self.cfg.imei,
            "mac": self.cfg.mac,
            "model": self.cfg.model,
            "sdk": self.cfg.sdk,
            "mod": self.cfg.mod,
        }

    def _add_cn_device_fields(self, payload: dict) -> dict:
        payload.update(self._device_fields())
        payload["serviceTime"] = _now_ms()
        payload["checkcode"] = compute_cn_checkcode(payload)
        return payload

    def _inner_base(self, now_ms: str) -> dict:
        c = self.cfg
        return {
            "deviceName": f"{c.mobile_brand}{c.mobile_model}",
            "deviceType": c.device_type,
            "imeiMD5": c.imei_md5,
            "mobileBrand": c.mobile_brand,
            "mobileModel": c.mobile_model,
            "networkOperator": c.network_operator,
            "networkType": c.network_type,
            "osType": "Android",
            "osVersion": c.os_version,
            "random": secrets.token_hex(16).upper(),
            "softType": c.soft_type,
            "timeStamp": now_ms,
            "version": c.cn_app_inner_version,
        }

    def _token_envelope(self, inner: dict, vin: str | None = None, identifier_type: int | None = None) -> tuple[dict, str]:
        """登录后的通用信封：内层 AES 加密 + 签名 + WBSK 外层。返回 (outer, content_key)。"""
        c = self.cfg
        now_ms = _now_ms()
        content_key = md5_hex(self.session["encry_token"])
        sign_key = md5_hex(self.session["sign_token"])
        encry_data = aes_encrypt_hex(compact_json(inner), content_key)
        ident = self.session.get("super_id") or self.session.get("user_id")
        if identifier_type is not None:
            id_type = identifier_type
        elif inner.get("vin"):
            id_type = 0 if self.cfg.is_owner else 1
        else:
            id_type = 2
        sign_fields = dict(inner)
        sign_fields.update({
            "appChannel": c.app_channel,
            "identifier": ident,
            "identifierType": id_type,
            "imeiMD5": c.imei_md5,
            "reqTimestamp": now_ms,
            "targetBrand": c.target_brand,
            "vehicleBrand": c.vehicle_brand,
        })
        if inner.get("vin"):
            sign_fields["objective"] = inner["vin"]
        sign = sha1_mixed(build_sign_string(sign_fields, sign_key))
        outer = {
            "appChannel": c.app_channel,
            "encryData": encry_data,
            "identifier": ident,
            "identifierType": id_type,
            "imeiMD5": c.imei_md5,
            "objective": inner.get("vin") or None,
            "outModelTypes": None,
            "reqTimestamp": now_ms,
            "sign": sign,
            "softType": None,
            "targetBrand": c.target_brand,
            "vehicleBrand": c.vehicle_brand,
            "version": None,
        }
        self._add_cn_device_fields(outer)
        return outer, content_key

    # ----------------------------------------------------------------- 登录
    def login(self) -> dict:
        c = self.cfg
        if not c.username or not c.password:
            raise BydError("未配置账号或密码")
        now_ms = _now_ms()
        random = secrets.token_hex(16).upper()
        login_key = pwd_login_key(c.password)
        inner = {
            "appInnerVersion": c.cn_app_inner_version,
            "appVersion": c.cn_app_version,
            "bluetoothMac": "",
            "city": "",
            "configVersion": "10000",
            "deviceType": c.device_type,
            "devicename": f"{c.mobile_brand}{c.mobile_model}",
            "imeiMD5": c.imei_md5,
            "isAuto": "0",
            "latitude": "",
            "longitude": "",
            "mobileBrand": c.mobile_brand,
            "mobileModel": c.mobile_model,
            "networkOperator": c.network_operator,
            "networkType": c.network_type,
            "osType": "Android",
            "osVersion": c.os_version,
            "random": random,
            "softType": c.soft_type,
            "timeStamp": now_ms,
        }
        encry_data = aes_encrypt_hex(compact_json(inner), login_key)
        sign_fields = dict(inner)
        sign_fields.update({
            "appChannel": c.app_channel,
            "identifier": c.username,
            "loginType": 0,
            "reqTimestamp": now_ms,
            "targetBrand": c.target_brand,
        })
        sign = sha1_mixed(build_sign_string(sign_fields, md5_hex(c.password)))
        outer = {
            "appChannel": c.app_channel,
            "encryData": encry_data,
            "identifier": c.username,
            "imeiMD5": c.imei_md5,
            "isAuto": "0",
            "loginType": 0,
            "reqTimestamp": now_ms,
            "sign": sign,
            "targetBrand": c.target_brand,
        }
        resp = self._post(EP_LOGIN, outer)
        if str(resp.get("code")) != "0":
            raise BydError(f"登录失败: code={resp.get('code')} message={resp.get('message', '')}", resp.get("code"), resp)
        respond = resp.get("respondData")
        if not isinstance(respond, str) or not respond:
            raise BydError("登录响应缺少 respondData", resp.get("code"), resp)
        inner_resp = json.loads(aes_decrypt_hex(respond, login_key))
        token = inner_resp.get("token") or {}
        encry_token = str(token.get("encryToken") or token.get("encryptToken") or "")
        sign_token = str(token.get("signToken") or "")
        super_id = str(token.get("superId") or "")
        brand_user = ""
        rel_map = token.get("superBindRelationDtoMap") or {}
        if isinstance(rel_map, dict) and c.target_brand in rel_map:
            brand_user = str((rel_map[c.target_brand] or {}).get("userId") or "")
        user_id = brand_user or super_id
        if not (user_id and sign_token and encry_token):
            raise BydError("登录响应缺少 token 字段", resp.get("code"), inner_resp)
        self.session = {
            "user_id": user_id,
            "super_id": super_id,
            "sign_token": sign_token,
            "encry_token": encry_token,
        }
        return dict(self.session)

    # ----------------------------------------------------------------- 车辆
    def get_vehicles(self) -> list[dict]:
        now_ms = _now_ms()
        inner = {"appUiName": "", **self._inner_base(now_ms)}
        outer, content_key = self._token_envelope(inner)
        resp = self._post(EP_VEHICLE_LIST, outer)
        if str(resp.get("code")) != "0":
            raise BydError(f"获取车辆列表失败: code={resp.get('code')} message={resp.get('message', '')}", resp.get("code"), resp)
        data = json.loads(aes_decrypt_hex(resp["respondData"], content_key))
        if isinstance(data, dict):
            data = data.get("diLinkAutoInfoList") or []
        return [v for v in data if isinstance(v, dict) and v.get("vin")]

    def realtime_request(self, vin: str) -> tuple[dict, str]:
        now_ms = _now_ms()
        inner = {**self._inner_base(now_ms), "energyType": "0", "support": "0", "tboxVersion": self.cfg.tbox_version, "vin": vin}
        outer, content_key = self._token_envelope(inner, vin)
        resp = self._post(EP_RT_REQUEST, outer)
        return resp, content_key

    def realtime_result(self, vin: str, serial: str, content_key: str) -> dict:
        now_ms = _now_ms()
        inner = {**self._inner_base(now_ms), "energyType": "0", "support": "0", "tboxVersion": self.cfg.tbox_version, "vin": vin,
                 "requestSerial": serial}
        outer, _ = self._token_envelope(inner, vin)
        resp = self._post(EP_RT_RESULT, outer)
        if str(resp.get("code")) != "0":
            raise BydError(f"车况查询失败: code={resp.get('code')} message={resp.get('message', '')}", resp.get("code"), resp)
        return json.loads(aes_decrypt_hex(resp["respondData"], content_key))

    def gps_info(self, vin: str) -> dict:
        """车辆定位（CN 版）：/vehicleInfo/gps/locationRequestService 同步返回经纬度与 GPS 时间戳。"""
        inner = {**self._inner_base(_now_ms()), "vin": vin}
        outer, content_key = self._token_envelope(inner, vin)
        resp = self._post(EP_GPS_REQUEST, outer)
        code = str(resp.get("code"))
        if code != "0":
            raise BydError(f"定位请求失败: code={code} message={resp.get('message', '')}", code, resp)
        rd = resp.get("respondData")
        body = {}
        if isinstance(rd, str) and rd:
            try:
                body = json.loads(aes_decrypt_hex(rd, content_key))
            except Exception:
                body = {}
        if isinstance(body.get("data"), dict):
            merged = dict(body)
            merged.update(body["data"])
            body = merged
        if not isinstance(body, dict):
            body = {}
        # 统一字段名
        out = {
            "latitude": body.get("latitude"),
            "longitude": body.get("longitude"),
            "gpsTimeStamp": body.get("gpsTimeStamp"),
            "onlineStatus": body.get("onlineStatus"),
            "raw": body,
        }
        return out

    def trip_list(self, vin: str, day: str = "", page_size: int = 2) -> list:
        """行程列表（/tripReport/list）：按天分页；部分授权账号可能返回空列表。"""
        inner = {
            **self._inner_base(_now_ms()),
            "vin": vin,
            "appChannel": "99",
            "pageSize": str(page_size),
            "random": secrets.token_hex(8),
            "day": day,
            "deviceName": self.cfg.device_name or f"{self.cfg.mobile_brand}{self.cfg.mobile_model}",
            "beginTime": "",
            "brandUserId": str(self.session.get("user_id") or ""),
        }
        outer, ck = self._token_envelope(inner, vin)
        resp = self._post(EP_TRIP_LIST, outer)
        if str(resp.get("code")) != "0":
            raise BydError(f"行程查询失败: code={resp.get('code')} message={resp.get('message', '')}", resp.get("code"), resp)
        rd = resp.get("respondData")
        if not isinstance(rd, str) or not rd:
            return []
        try:
            data = json.loads(aes_decrypt_hex(rd, ck))
        except Exception:
            return []
        if isinstance(data, dict):
            data = data.get("list") or data.get("data") or data.get("tripList") or []
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
        return []

    def poll_realtime(self, vin: str, attempts: int = 8, interval: float = 1.5) -> dict:
        """触发一次实时车况查询并轮询结果。"""
        first, content_key = self.realtime_request(vin)
        serial = None
        for key in ("requestSerial", "serial", "data"):
            if isinstance(first.get(key), str):
                serial = first[key]
                break
        if not serial:
            rd = first.get("respondData")
            if isinstance(rd, str) and rd:
                try:
                    body = json.loads(aes_decrypt_hex(rd, content_key))
                    serial = body.get("requestSerial") or body.get("serial")
                except Exception:
                    pass
        if not serial:
            raise BydError(f"实时查询未返回 requestSerial: {first}", first.get("code"), first)
        last = {}
        for _ in range(attempts):
            time.sleep(interval)
            last = self.realtime_result(vin, str(serial), content_key)
            if self._realtime_ready(last):
                return last
        return last

    @staticmethod
    def _realtime_ready(data: dict) -> bool:
        if not isinstance(data, dict):
            return False
        if str(data.get("onlineState")) == "2":
            return False
        for key in ("vehicleInfo", "vehicleRealTimeInfo", "data"):
            if data.get(key):
                return True
        return bool(data)

    # ----------------------------------------------------------------- 车控
    def verify_pin(self, vin: str, pin: str | None = None) -> dict:
        pin = pin or self.cfg.pin
        if not pin:
            raise BydError("未配置控车密码 PIN")
        now_ms = _now_ms()
        inner = {
            "commandPwd": md5_hex(pin),
            "deviceType": self.cfg.device_type,
            "functionType": "remoteControl",
            "imeiMD5": self.cfg.imei_md5,
            "networkType": self.cfg.network_type,
            "random": secrets.token_hex(16).upper(),
            "timeStamp": now_ms,
            "version": self.cfg.cn_app_inner_version,
            "vin": vin,
        }
        outer, content_key = self._token_envelope(inner, vin)
        resp = self._post(EP_VERIFY_PWD, outer)
        data = None
        rd = resp.get("respondData")
        if isinstance(rd, str) and rd:
            try:
                data = json.loads(aes_decrypt_hex(rd, content_key))
            except Exception:
                data = rd
        return {"code": str(resp.get("code")), "message": resp.get("message", ""), "data": data}

    def remote_control(self, vin: str, command: str, control_params: dict | None = None,
                       poll: bool = True, attempts: int = 8, interval: float = 1.5) -> dict:
        pin = self.cfg.pin
        if not pin:
            raise BydError("未配置控车密码 PIN")
        now_ms = _now_ms()
        inner = {
            "appChannel": self.cfg.app_channel,
            "asyncControl": "0",
            "autoType": self.cfg.auto_type,
            "commandPwd": md5_hex(pin),
            "commandType": command,
            "controlParamsMap": compact_json(control_params) if control_params else "",
            "deviceName": self.cfg.device_name or f"{self.cfg.mobile_brand}{self.cfg.mobile_model}",
            "deviceType": self.cfg.device_type,
            "identifierType": 1 if self.cfg.is_owner else 0,
            "imeiMD5": self.cfg.imei_md5,
            "networkOperator": self.cfg.network_operator,
            "networkType": self.cfg.network_type,
            "osType": "Android",
            "osVersion": self.cfg.os_version,
            "random": secrets.token_hex(16).upper(),
            "softType": self.cfg.soft_type,
            "tboxVersion": self.cfg.tbox_version,
            "timeStamp": now_ms,
            "version": self.cfg.cn_app_inner_version,
            "vin": vin,
        }
        outer, content_key = self._token_envelope(inner, vin)
        resp = self._post(EP_REMOTE_CONTROL, outer)
        code = str(resp.get("code"))
        if code != "0":
            raise BydError(f"车控指令失败: code={code} message={resp.get('message', '')}", code, resp)
        serial = None
        rd = resp.get("respondData")
        if isinstance(rd, str) and rd:
            try:
                body = json.loads(aes_decrypt_hex(rd, content_key))
                serial = body.get("requestSerial") or body.get("serial")
            except Exception:
                pass
        if not serial:
            serial = resp.get("requestSerial")
        if not poll or not serial:
            return {"code": code, "requestSerial": serial, "result": None}
        last = {}
        for _ in range(attempts):
            time.sleep(interval)
            inner2 = {**self._inner_base(_now_ms()), "vin": vin, "requestSerial": str(serial)}
            outer2, ck2 = self._token_envelope(inner2, vin)
            r2 = self._post(EP_REMOTE_RESULT, outer2)
            rd2 = r2.get("respondData")
            if isinstance(rd2, str) and rd2:
                try:
                    last = json.loads(aes_decrypt_hex(rd2, ck2))
                except Exception:
                    last = {"raw": rd2}
            state = str(last.get("controlState", ""))
            if state in ("1", "2"):
                return {"code": code, "requestSerial": serial, "result": last,
                        "success": state == "1"}
        return {"code": code, "requestSerial": serial, "result": last, "success": None}
