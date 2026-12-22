#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mitmproxy 插件：抓取极氪 iOS App 的 Authorization Token

用法（Mac 上）：
  brew install mitmproxy
  mitmdump -s zeekr_token_capture.py --listen-port 8888

抓到后 Token 自动写入 ~/zeekr-token.txt，终端会打印账号/设备信息。
只认 iOS 端 Token（JWT 里 lastLoginDeviceId 非 0），Web 端自动跳过。
"""
import base64
import json
import os
import re

OUT = os.path.expanduser("~/zeekr-token.txt")
JWT_RE = re.compile(r"^Bearer\s+eyJ[\w-]+\.[\w-]+\.[\w-]*$", re.I)
_found = False


def _payload(token):
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        return json.loads(base64.urlsafe_b64decode(part).decode("utf-8", "replace"))
    except Exception:
        return {}


def request(flow):
    global _found
    if _found:
        return
    host = flow.request.pretty_host
    if "zeekrlife.com" not in host:
        return
    auth = flow.request.headers.get("Authorization", "")
    if not JWT_RE.match(auth.strip()):
        return
    token = auth.strip()
    info = _payload(token.split(None, 1)[1])
    sub = info.get("sub")
    if isinstance(sub, str):
        try:
            sub = json.loads(sub)
        except Exception:
            sub = {}
    sub = sub if isinstance(sub, dict) else {}
    login = sub.get("accountLoginInfoDTO") or {}
    device = str(login.get("lastLoginDeviceId") or "")
    platform = str(login.get("platform") or "")
    acct = ((sub.get("accountInfoDTO") or {}).get("accountId") or "")
    if not device or device == "0":
        print("[跳过] Web 端 Token（deviceId=0），需要 iOS App 的 Token")
        return
    _found = True
    with open(OUT, "w") as f:
        f.write(token + "\n")
    print("\n[成功] Token 已保存到: %s" % OUT)
    print("   账号: %s" % acct)
    print("   设备: %s" % device)
    print("   平台: %s\n" % platform)
