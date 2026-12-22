#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""极氪 App 每日签到 / 步数 / 任务 / 领奖 —— Python 移植版

来源逻辑：github.com/m20104600/zeekr-checkin  parts/core.js
  - 移植基准：v3.3.8（2026-11-15）的 parts/core.js
  - 已同步至 v3.5.1（2026-12-09）变更：
      · v3.3.10/v3.5.0 碎片批量领取「结果未确认」保护（响应异常不重复提交）
      · 能量球积攒逻辑已实现但**默认关闭**（v3.5.1 起 WALKTHRESHOLD 默认 0=全领；
        v3.4.0 曾默认 2000g，上游 5 天后回退，推测因跨天有效期未验证）。
        如需积攒：--walk-threshold 2000
    zeekrSelectWalkBalls 已与上游 JS 逐例对照一致。
  - 未同步项：青龙面板月度统计、Telegram 图片通知（面板/推送层，与本版无关）。
  - 后续如上游 core.js 的接口/签名真的变动，需重新比对再同步。
仅供个人学习与自用。零第三方依赖，Python 3.6+。

用法：
  python3 zeekr_checkin.py --token 'Bearer eyJ...'            # 全流程
  python3 zeekr_checkin.py --token-file /path/to/token.txt    # 从文件读
  python3 zeekr_checkin.py --mode sign --token ...            # 只签到+任务
  python3 zeekr_checkin.py --mode claim --token ...           # 只领取
  python3 zeekr_checkin.py --selftest                          # 离线自测（不发请求）

环境变量等价：ZEEKR_TOKEN / ZEEKR_TOKEN_FILE / ZEEKR_MODE / ZEEKR_STEPS /
ZEEKR_POLL / ZEEKR_APPVER / ZEEKR_TAG / ZEEKR_NOTIFY_URL(可选 webhook)
"""
from __future__ import print_function

import argparse
import base64
import hashlib
import json
import os
import random
import re
import sys
import time
import datetime
import urllib.request
import urllib.error

BASE = "https://api-gw-toc.zeekrlife.com"
SECRET = "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCz09z6e9WOcNq+nUMX8Vq1Xe2EmJxuR3XbturefioF)E(Fl"
APP_ID = 1570277888
DEFAULT_APPVER = "4.9.33"

API = {
    "signIn":       "/zeekrlife-mp-val/toc/v1/zgreen/center",
    "taskMsg":      "/zeekrlife-mp-mkt/open/v1/taskProgress/taskMsg",
    "walkData":     "/zeekrlife-mp-val/v1/walkData/initDayWalkData",
    "articleDetail": "/zeekrlife-bbs-theme/v1/invitation/pub/detail",
    "squareList":   "/zeekrlife-bbs-theme/v1/invitation/pub/list",
    "fabulous":     "/zeekrlife-bbs-theme/v1/clicks/fabulous",
    "uncollected":  "/zeekrlife-mp-val/v1/carEnergy/getUncollectedBallsPageNew",
    "claimDebris":  "/zeekrlife-mp-mkt/toc/v1/apply/batchApply",
    "claimSevenDayLottery": "/zeekrlife-mp-mkt/toc/v1/applyV2/apply",
    "claimWalk":    "/zeekrlife-mp-val/v1/carEnergy/collectedAllEnergy",
    "claimIntegral": "/zeekrlife-mp-val/v1/carEnergy/collectIntegralZeekrBalls",
    "festival":     "/zeekrlife-mp-sic/v1/feign/signincalendar/festival",
    "taskGet":      "/zeekrlife-mp-sic/v1/signinzgreen/toc/taskGet",
}

VAL_DEBRIS = "DEBRIS"
VAL_WALK = "CARBON_VALUE"
VAL_INTEGRAL = "ZEEKR_VALUE"
SCENE_SEVEN_DAY = "SIGN_CONTINUOUS_7_LOTTERY"
RECORD_SEVEN_DAY = "zgreen_7day_activity"
TASK_ARTICLE = "阅读文章"
TASK_WALK = "步行3000步"
TASK_PRAISE = "每周点赞帖子"

CHARS = "ABCDEFGHJKMNPQRSTWXYZabcdefhijkmnprstwxyz1234567890"


# ---------------- 工具 ----------------

def log(msg):
    print(msg, flush=True)


def now_cst():
    return datetime.datetime.now(datetime.timezone.utc).astimezone(
        datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y/%m/%d %H:%M:%S")


def cst_date(ts=None):
    dt = datetime.datetime.fromtimestamp(
        ts if ts is not None else time.time(), datetime.timezone.utc
    ).astimezone(datetime.timezone(datetime.timedelta(hours=8)))
    return dt.strftime("%Y/%m/%d")


def rand_int(a, b):
    return random.randint(a, b)


def rand_nonce(n=15):
    return "".join(random.choice(CHARS) for _ in range(n))


def sha1_hex(s):
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def b64e(s):
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def b64d(s):
    s = s.replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s).decode("utf-8", "replace")


def clean_token(t):
    if t is None:
        return ""
    s = re.sub(u"[\u200b-\u200f\ufeff\u2060\u00a0\t\r\n]", " ", str(t))
    s = s.strip().strip('"\'')
    i = re.search(r"Bearer\s", s, re.I)
    if i and i.start() > 0:
        s = s[i.start():]
    s = re.sub(r"\s+", " ", s).strip()
    if s and not re.match(r"^Bearer\s", s, re.I) and re.match(r"^eyJ[\w-]+\.[\w-]+\.", s):
        s = "Bearer " + s
    if s and not re.match(r"^Bearer\s+[\w-]+\.[\w-]+\.[\w-]*$", s):
        return ""   # 占位符 / 不完整
    return s


def parse_json_exact(raw):
    """大整数(>=16位)转字符串，避免 JS 侧精度问题（与仓库 zeekrParseJsonExact 等价）"""
    def repl(m):
        v = m.group(0)
        if v.startswith('"'):
            return v
        if re.match(r"^-?\d{16,}$", v):
            return '"' + v + '"'
        return v
    pattern = r'"(?:\\.|[^"\\])*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?'
    return json.loads(re.sub(pattern, repl, raw))


def parse_token(token):
    """从 JWT payload 提取 accountId / deviceId / exp / 签发平台"""
    part = re.sub(r"^Bearer\s+", "", token, flags=re.I).split(".")
    payload = {}
    if len(part) >= 2:
        try:
            payload = parse_json_exact(b64d(part[1]))
        except Exception:
            payload = {}
    sub = payload.get("sub")
    sub_raw = sub if isinstance(sub, str) else json.dumps(sub or {}, ensure_ascii=False)
    m_acc = re.search(r'"accountId"\s*:\s*"?(\d{10,})', sub_raw)
    account_id = m_acc.group(1) if m_acc else ""
    if not account_id and isinstance(sub, dict):
        info = sub.get("accountInfoDTO") or {}
        account_id = str(info.get("accountId", ""))
    m_dev = re.search(r'"lastLoginDeviceId"\s*:\s*"([^"]+)"', sub_raw)
    device_id = m_dev.group(1) if m_dev else ""
    if not device_id and isinstance(sub, dict):
        login = sub.get("accountLoginInfoDTO") or {}
        device_id = str(login.get("lastLoginDeviceId", ""))
    try:
        exp = int(float(payload.get("exp") or 0)) * 1000
    except (TypeError, ValueError):
        exp = 0
    source = ""
    if isinstance(sub, dict):
        source = str((sub.get("accountLoginInfoDTO") or {}).get("platform", ""))
    days_left = int((exp - time.time() * 1000) / 86400000) if exp else 999
    return {"accountId": account_id, "deviceId": str(device_id), "sourcePlatform": source,
            "exp": exp, "daysLeft": days_left}


def headers(token, appver, device_id, source_platform, path, method):
    ts = str(int(time.time() * 1000))
    nonce = rand_nonce(15)
    h = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh-Hans;q=0.9",
        "Authorization": token,
        "x_ca_key": "H5-SIGN-SECRET-KEY",
        "x_ca_nonce": nonce,
        "x_ca_timestamp": ts,
        "x_ca_sign": sha1_hex("".join(sorted([SECRET, nonce, ts]))),
        "WorkspaceId": "prod",
        "Version": "2",
        "app_type": "h5",
        "app_code": "toc_h5_green_zeekrapp",
        "platform": "WEB_PC" if source_platform == "WEB_PC" else "",
        "platform_h5": "IOS",
        "risk_platform": "h5",
        "riskTimeStamp": ts,
        "riskVersion": "1",
        "device_id": device_id or "",
        "x_gray_code": "gray45",
        "AppId": "ONEX97FB91F061405",
        "X-CORS-ONEX97FB91F061405-prod": "1",
        "Eagleeye-Sessionid": "",
        "Eagleeye-Traceid": "",
        "Origin": "https://activity-h5.zeekrlife.com",
        "Referer": "https://activity-h5.zeekrlife.com/",
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) zeekr_iOS_v" + appver,
    }
    if method == "GET":
        h.pop("Content-Type", None)
    if path not in (API["walkData"], API["uncollected"]):
        h.pop("x_gray_code", None)
    if path != API["claimDebris"]:
        h.pop("riskVersion", None)
    return h


def is_auth_dead(status, data):
    if status in (401, 403):
        return True
    if not data or data.get("code") == "000000":
        return False
    if str(data.get("code")) == "000009":
        return True
    msg = str(data.get("msg") or data.get("message") or "")
    return bool(re.search(u"认证失败|未授权|授权失败|登录(已)?(失效|过期)|未登录|请重新登录|请先登录|token\\s*(失效|过期|无效|invalid|expired)", msg, re.I))


class AuthDead(Exception):
    pass


def http_request(url, method="GET", headers=None, body=None, timeout=20):
    data = None
    if method == "POST":
        data = json.dumps(body if body is not None else {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        # 网络错误（超时/DNS/TLS）统一降级为 status=0，由调用方判断能否重试
        return 0, json.dumps({"msg": "%s: %s" % (type(e).__name__, e)})


class Client(object):
    def __init__(self, token, appver=DEFAULT_APPVER):
        self.token = token
        info = parse_token(token)
        self.account_id = info["accountId"]
        self.device_id = info["deviceId"]
        self.source_platform = info["sourcePlatform"]
        self.appver = appver
        self.auth_dead = False
        self.info = info

    def request(self, path, method="POST", body=None, timeout=20):
        if self.auth_dead:
            raise AuthDead("认证失败，已停止后续请求")
        h = headers(self.token, self.appver, self.device_id, self.source_platform, path, method)
        status, text = http_request(BASE + path, method, h, body, timeout)
        # 碎片领取遇 5xx / 网络异常：结果不可知，不当作可重试，交给上层标记"未确认"
        if path == API["claimDebris"] and (status >= 500 or status == 0):
            return {"code": "HTTP_ERROR" if status >= 500 else "NETWORK_ERROR",
                    "msg": "领取服务响应异常" if status >= 500 else "领取请求网络异常"}
        try:
            data = parse_json_exact(text)
        except Exception:
            data = {"code": "PARSE_ERROR", "msg": "响应不是有效 JSON"}
        if is_auth_dead(status, data):
            self.auth_dead = True
            raise AuthDead("认证失败（HTTP %s, code=%s）；请检查或重新抓取 Token" % (status, data.get("code")))
        if path == API["claimDebris"] and isinstance(data.get("data"), list):
            for item in data["data"]:
                if is_auth_dead(200, item):
                    self.auth_dead = True
                    raise AuthDead("碎片领取返回认证失败")
        return data

    def get(self, path):
        return self.request(path, "GET")

    def post(self, path, body=None):
        return self.request(path, "POST", body or {})


# ---------------- 业务步骤 ----------------

def sign_in(c):
    data = c.post(API["signIn"], {})
    if data.get("code") == "000000":
        info = (data.get("data") or {}).get("signInZgreenInfo") or []
        today = next((t for t in info if t.get("taskName") == "每日签到"), None)
        streak = next((t for t in info if str(t.get("taskName", "")).startswith("连续签到")), None)
        msg = "签到成功" + ("（今日已签到）" if today and today.get("taskStatus") else "")
        if streak:
            msg += " | " + str(streak.get("taskName"))
        log("[极氪] ✅ " + msg)
        return True
    log("[极氪] ❌ 签到失败: " + str(data.get("msg") or data))
    return False


def encode_step_secret(steps, layers=6):
    out = str(steps) + "_salt"
    for _ in range(layers):
        out = b64e(out)
    return out


def sync_walk(c, steps):
    base = {"stepCounts": steps, "stepCountsSecret": encode_step_secret(steps), "sourceType": 20}
    body = dict(base)
    if c.account_id:
        body["accountId"] = c.account_id
    data = c.post(API["walkData"], body)
    if data.get("code") != "000000" and c.account_id:
        log("[极氪] ⚠️ 带 accountId 上报失败，改用不带重试")
        data = c.post(API["walkData"], base)
    if data.get("code") == "000000":
        log("[极氪] 🚶 步数上报成功: %d 步" % steps)
        return True
    log("[极氪] ❌ 步数上报失败: " + str(data.get("msg") or data))
    return False


def task_done(t):
    if not t:
        return True
    dto = t.get("taskTakeDTO") or {}
    return (dto.get("currentComplete") or 0) >= (dto.get("maxCompleteLimit") or 1)


def get_tasks(c):
    data = c.post(API["taskMsg"], {
        "activityRecord": "medal_compose_task_manage",
        "optional": {"fetchTaskTakeAndReachTimesInfo": True},
    })
    if data.get("code") != "000000":
        log("[极氪] ❌ 查询任务列表失败: " + str(data.get("msg") or data))
        return []
    return (data.get("data") or {}).get("taskReachMsgList") or []


def read_article(c, tasks):
    task = next((t for t in tasks if t.get("name") == TASK_ARTICLE), None)
    if not task:
        return None
    if task_done(task):
        log("[极氪] 📖 阅读文章: 今日已完成，跳过")
        return None
    url = ((task.get("doc") or {}).get("path")) or ""
    m = re.search(r"acticleId=([^&]+)", url)   # 仓库里就是 acticleId 这个拼写
    if not m:
        log("[极氪] ❌ 阅读文章: 任务里没拿到文章 ID")
        return None
    article_id = m.group(1)
    data = c.get(API["articleDetail"] + "?id=" + article_id)
    if data.get("code") == "000000":
        title = (data.get("data") or {}).get("title") or article_id
        log("[极氪] 📖 阅读文章成功: " + str(title))
        return data.get("data") or {"id": article_id}
    log("[极氪] ❌ 阅读文章失败: " + str(data.get("msg") or data))
    return None


def like_post(c, target):
    data = c.post(API["fabulous"], {
        "moduleId": str(target.get("id")),
        "accountId": c.account_id,
        "fabulousState": 1,
        "moduleType": 1,
        "toAccountId": str(target.get("accountId")),
        "invitationType": 2,
    })
    if data.get("code") == "000000":
        title = target.get("title")
        label = u"《" + str(title)[:18] + u"》" if title else "帖子 " + str(target.get("id"))[-6:]
        log("[极氪] 👍 社区点赞成功: " + label)
        return True
    log("[极氪] ❌ 社区点赞失败: " + str(data.get("msg") or data))
    return None


def like_square_post(c):
    for page in (1, 2, 3):
        data = c.get(API["squareList"] + "?pageNo=%d&pageSize=20&sort=0" % page)
        items = ((data.get("data") or {}).get("list")) or []
        target = next((it for it in items if it and it.get("isFabulous") == 0 and it.get("id") and it.get("accountId")), None)
        if target:
            return like_post(c, target)
        if not items:
            break
    log("[极氪] ⚠️ 广场前三页没有可点赞的帖子")
    return None


def do_tasks(c, force_like=False):
    tasks = get_tasks(c)
    if not tasks:
        log("[极氪] ⚠️ 未取到任务列表（跳过做任务）")
        return []
    article = read_article(c, tasks)
    weekly = next((t for t in tasks if t.get("name") == TASK_PRAISE), None)
    if not force_like and task_done(weekly):
        log("[极氪] 👍 每周点赞帖子: 本周已完成，跳过")
    elif article and article.get("isFabulous") == 0 and article.get("id") and article.get("accountId"):
        like_post(c, article)
    else:
        like_square_post(c)
    return tasks


def get_uncollected(c):
    data = c.post(API["uncollected"], {"accountId": c.account_id})
    if data.get("code") != "000000":
        log("[极氪] ❌ 查询可领取奖品失败: " + str(data.get("msg") or data))
        raise RuntimeError("查询可领取奖品失败")
    items = ((data.get("data") or {}).get("uncollectedVal")) or []
    groups = {"debris": [], "walk": [], "integral": [], "lottery": []}
    for it in items:
        it = it or {}
        if it.get("sceneCode") == SCENE_SEVEN_DAY:
            groups["lottery"].append(it)
        elif it.get("valDefineCode") == VAL_DEBRIS:
            groups["debris"].append(it)
        elif it.get("valDefineCode") == VAL_WALK:
            groups["walk"].append(it)
        elif it.get("valDefineCode") == VAL_INTEGRAL:
            groups["integral"].append(it)
    summary = "%d 个碎片, %d 个七日抽奖球, %d 个能量球, %d 个极值" % (
        len(groups["debris"]), len(groups["lottery"]), len(groups["walk"]), len(groups["integral"]))
    if any(groups.values()):
        log("[极氪] 📦 可领取: " + summary)
    return groups


def fail_reason(rec, fallback=""):
    if not isinstance(rec, dict):
        return str(fallback or "")
    for k in ("msg", "message", "errorMsg", "remark"):
        if rec.get(k):
            return str(rec[k])
    if isinstance(rec.get("code"), str) and rec.get("code"):
        return rec["code"]
    return str(fallback or json.dumps(rec, ensure_ascii=False)[:160])


def debris_name(r):
    snap = (((r or {}).get("invoice") or {}).get("materialSnapshot")) or {}
    name = snap.get("name") or "碎片"
    frag = ((snap.get("medalTemplateSnapshot") or {}).get("name")) or ""
    return name + "(" + frag + ")" if frag else name


def walk_threshold(raw):
    """能量球积攒门槛：0/off 关闭（v3.5.1 起的默认）；非法值安全回退 0"""
    s = str(raw if raw is not None else "").strip().lower()
    if re.match(r"^(0|off|false|no)$", s):
        return 0
    if not re.match(r"^[1-9]\d{0,4}$", s):
        return 0
    n = int(s)
    return n if n <= 10000 else 0


def select_walk_balls(items, threshold):
    """选「达到门槛且超出最少」的一组；返回 None = 数据异常，应延后不领"""
    if not threshold:
        return list(items)
    # paths[s] = 组合节点（prev, idx），O(threshold) 内存
    paths = [None] * threshold
    paths[0] = {"prev": None, "idx": -1}
    best, best_sum, total = None, None, 0
    for i, it in enumerate(items):
        raw = it.get("val") if it else None
        if not it or not it.get("id") or not re.match(r"^\d+$", str(raw if raw is not None else "")):
            return None
        value = int(raw)
        if value < 0:
            return None
        total += value
        if value == 0:
            continue
        for s in range(threshold - 1, -1, -1):
            if paths[s] is None:
                continue
            sm = s + value
            if sm >= threshold:
                if best_sum is None or sm < best_sum:
                    best_sum, best = sm, {"prev": paths[s], "idx": i}
            elif paths[sm] is None:
                paths[sm] = {"prev": paths[s], "idx": i}
    if total < threshold or not best:
        return []
    selected, node = [], best
    while node and node["idx"] >= 0:
        selected.append(items[node["idx"]])
        node = node["prev"]
    selected.reverse()
    return selected


def carbon_task_state(tasks):
    """减碳2000g 任务状态：done / pending / unknown"""
    matches = [t for t in (tasks or []) if t and t.get("name") == "减碳2000g"]
    if len(matches) != 1:
        return "unknown"
    d = matches[0].get("taskTakeDTO") or {}
    cur, mx = d.get("currentComplete"), d.get("maxCompleteLimit")
    if cur is None or mx is None:
        return "unknown"
    if not re.match(r"^\d+$", str(cur)) or not re.match(r"^[1-9]\d*$", str(mx)):
        return "unknown"
    return "done" if int(cur) >= int(mx) else "pending"


def claim_walk(c, items):
    total, failed = 0, []
    for it in items:
        try:
            val = int(it.get("val") or 0)
        except (TypeError, ValueError):
            val = 0
        data = c.post(API["claimWalk"], {"energyIds": [it.get("id")]})
        if data.get("code") == "000000":
            total += val
            log("[极氪] ♻️ 能量球已领: +%s" % val)
        else:
            why = fail_reason(data.get("data"), str(data.get("msg") or ""))
            failed.append({"id": it.get("id"), "label": "%sg 能量球" % val, "reason": why[:160]})
            log("[极氪] ❌ 能量球领取失败（%sg）: %s" % (val, why))
        time.sleep(rand_int(800, 1500) / 1000.0)
    return {"val": total, "failed": failed}


def claim_integral(c, items):
    total, failed = 0, []
    for it in items:
        val = it.get("val") or 0
        data = c.post(API["claimIntegral"], {"energyIds": [it.get("id")]})
        if data.get("code") == "000000":
            total += val
            log("[极氪] 🏆 极值已领: +%s" % val)
        else:
            why = fail_reason(data.get("data"), str(data.get("msg") or ""))
            failed.append({"id": it.get("id"), "label": "%s 极值" % val, "reason": why[:160]})
            log("[极氪] ❌ 极值领取失败（%s）: %s" % (val, why))
        time.sleep(rand_int(800, 1500) / 1000.0)
    return {"val": total, "failed": failed}


def claim_debris(c, items, unconfirmed=None):
    """批量领取碎片。响应不可确认成功/失败时标记 unconfirmed，本次不重复提交。"""
    if unconfirmed is None:
        unconfirmed = {}
    if not items:
        return {"claimed": [], "failed": []}
    def to_cmd(it):
        return {"record": it.get("eventCode"),
                "payContent": {"bubbleAssetsId": it.get("id")},
                "applyExt": {"origin": it.get("sourceId")}}
    def label(it):
        return str(it.get("sourceId") or it.get("sceneRemark") or it.get("id"))
    def mark_unknown(it, reason):
        entry = {"id": it.get("id"), "label": label(it),
                 "reason": reason + "，结果未确认", "unconfirmed": True}
        unconfirmed[it.get("id")] = entry
        return entry

    data = c.post(API["claimDebris"], {"applyCmdList": [to_cmd(x) for x in items]})
    arr = data.get("data") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or data.get("code") != "000000"
            or not isinstance(arr, list) or len(arr) != len(items)):
        log("[极氪] ⚠️ 批量领取响应异常，结果未确认，本次不重复提交，稍后重新查询")
        return {"claimed": [], "failed": [mark_unknown(x, "批量领取响应异常") for x in items]}

    claimed, pending, failed = [], [], []
    for i, r in enumerate(arr):
        item = items[i]
        why = fail_reason(r, str(data.get("msg") or ""))
        if isinstance(r, dict) and r.get("success") is True:
            claimed.append(debris_name(r))
        elif (not isinstance(r, dict) or r.get("success") is not False
              or re.search(u"处理中|请勿重复|已核销", why)):
            failed.append(mark_unknown(item, "批量单项状态不明"))
        else:
            pending.append({"item": item, "reason": why})
    if pending:
        log("[极氪] ⚠️ 批量领取有 %d 个失败，改为逐个重试" % len(pending))

    for p in pending:
        it = p["item"]
        one = c.post(API["claimDebris"], {"applyCmdList": [to_cmd(it)]})
        res = one.get("data") if isinstance(one, dict) else None
        first = res[0] if isinstance(res, list) and res else None
        why1 = fail_reason(first, str((one or {}).get("msg") or ""))
        if (not isinstance(one, dict) or one.get("code") != "000000"
                or not isinstance(res, list) or len(res) != 1
                or not isinstance(first, dict) or not isinstance(first.get("success"), bool)
                or re.search(u"处理中|请勿重复|已核销", why1)):
            failed.append(mark_unknown(it, "单项领取响应异常"))
            continue
        any_ok = False
        for r in res:
            if isinstance(r, dict) and r.get("success"):
                any_ok = True
                claimed.append(debris_name(r))
        if not any_ok:
            why = fail_reason(first, one.get("msg") or p["reason"])
            log("[极氪] ❌ 碎片领取失败（%s）: %s" % (label(it), why))
            failed.append({"id": it.get("id"), "label": label(it), "reason": why})
        time.sleep(rand_int(800, 1500) / 1000.0)
    if claimed:
        log("[极氪] 🧩 碎片奖励: " + "、".join(claimed))
    return {"claimed": claimed, "failed": failed}


def claim_lottery(c, items):
    claimed, failed = [], []
    for it in items:
        label = str(it.get("sourceId") or it.get("sceneRemark") or "七日连签抽奖球")
        data = c.post(API["claimSevenDayLottery"], {
            "record": RECORD_SEVEN_DAY,
            "fixedZgreenAssetId": it.get("id"),
            "optional": {"mappingMsg": True},
        })
        d = data.get("data") or {}
        if data.get("code") == "000000" and isinstance(d, dict) and d.get("success"):
            prize = ((((d.get("invoice") or {}).get("materialSnapshot")) or {}).get("name")) or "七日连签奖励"
            claimed.append(prize)
            log("[极氪] 🎁 七日连签奖励已领: " + str(prize))
        else:
            why = fail_reason(d, str(data.get("msg") or "七日连签领取失败"))
            log("[极氪] ❌ 七日连签奖励领取失败（%s）: %s" % (label, why))
            failed.append({"id": it.get("id"), "label": label, "reason": why})
        time.sleep(rand_int(1000, 2000) / 1000.0)
    return {"claimed": claimed, "failed": failed}


def claim_all(c, poll=False, waits=None, settle_sec=180, max_sec=600, walk_threshold=0):
    waits_ms = waits or [45000, 60000, 75000, 60000]
    silent_rounds, max_attempts = 3, 3
    start = time.time()
    claimed, attempts, failed_map = {}, {}, {}
    counts = {"debrisCount": 0, "lotteryCount": 0, "walkVal": 0, "integralVal": 0, "rounds": 0}
    empty_streak, last_claim = 0, None
    conclusion = ""
    unconfirmed_debris = {}      # 碎片：结果未确认的 id -> entry
    deferred_note = ""
    carbon_state = None
    carbon_claimed = 0           # 本次运行已领能量球碳值

    def bump(items):
        todo = []
        for it in items:
            key = it.get("id")
            n = attempts.get(key, 0) + 1
            attempts[key] = n
            if n <= max_attempts:
                todo.append(it)
        return todo

    def settle(items, fail_list):
        bad_ids = set(x.get("id") for x in (fail_list or []))
        for it in items:
            if it.get("id") not in bad_ids:
                claimed[it.get("id")] = 1
                failed_map.pop(it.get("id"), None)

    def merge_failed(lst):
        for x in (lst or []):
            failed_map[x.get("id")] = x

    while True:
        counts["rounds"] += 1
        got = get_uncollected(c)
        fresh = lambda k: [x for x in got[k] if x.get("id") not in claimed]
        # 结果未确认的碎片本轮不再提交
        d = [x for x in fresh("debris") if x.get("id") not in unconfirmed_debris]
        w, g, l = fresh("walk"), fresh("integral"), fresh("lottery")
        elapsed = (time.time() - start) * 1000

        # 能量球积攒：只在减碳任务未完成时，领「刚好达标且超出最少」的一组
        w_sel = w
        if walk_threshold and w:
            if carbon_state is None:
                try:
                    carbon_state = carbon_task_state(get_tasks(c))
                except Exception:
                    carbon_state = "unknown"
            remaining = max(0, walk_threshold - carbon_claimed)
            selected = select_walk_balls(w, remaining) if carbon_state == "pending" and remaining > 0 else []
            total_g = sum((int(x.get("val") or 0) if str(x.get("val") or "").isdigit() else 0) for x in w)
            if selected is None:
                selected, deferred_note = [], "能量球数据异常，暂不领取"
            elif carbon_state == "unknown":
                deferred_note = "减碳任务状态未确认，能量球暂不领取"
            elif carbon_state == "done" or not remaining:
                deferred_note = "今日减碳任务已完成或本次已达门槛，保留 %d 个能量球" % len(w)
            elif not selected:
                deferred_note = "能量球 %d 个共 %dg，未达 %dg，继续积攒" % (len(w), total_g, walk_threshold)
            else:
                deferred_note = ("其余 %d 个能量球保留" % (len(w) - len(selected))) if len(selected) < len(w) else ""
            w_sel = selected

        d_try, w_try, g_try, l_try = bump(d), bump(w_sel), bump(g), bump(l)
        if not (d_try or w_try or g_try or l_try):
            if d or w_sel or g or l:
                for it in d + w_sel + g + l:
                    if it.get("id") not in failed_map:
                        failed_map[it.get("id")] = {
                            "id": it.get("id"),
                            "label": str(it.get("sourceId") or it.get("sceneRemark") or it.get("id")),
                            "reason": "重试 %d 次仍未领到" % max_attempts}
                conclusion = "⚠️ 仍有 %d 项未领到（每项已重试 %d 次）" % (len(failed_map), max_attempts)
                break
            empty_streak += 1
            since_claim = (time.time() - (last_claim or start)) * 1000
            if not poll or (empty_streak >= silent_rounds and since_claim >= settle_sec * 1000):
                if failed_map:
                    parts = [str(x.get("label")) + "(" + str(x.get("reason")) + ")" for x in failed_map.values()]
                    conclusion = "⚠️ 复查结束，但仍有 %d 项领取失败：%s" % (len(failed_map), "、".join(parts))
                else:
                    conclusion = ("ℹ️ 能量球暂不领取" if deferred_note else
                                  ("✅ 复查确认：可取皆已领完" if poll else "✅ 本次查询无待领取奖励"))
                break
            wait = waits_ms[max(0, min(empty_streak - 1, len(waits_ms) - 1))]
            if elapsed + wait > max_sec * 1000:
                conclusion = "⏰ 观察到 %ds，到领取窗口上限" % int(elapsed / 1000)
                break
            time.sleep(wait / 1000.0)
        else:
            rw = claim_walk(c, w_try);    counts["walkVal"] += rw["val"];     carbon_claimed += rw["val"]; settle(w_try, rw["failed"]); merge_failed(rw["failed"])
            rg = claim_integral(c, g_try); counts["integralVal"] += rg["val"]; settle(g_try, rg["failed"]);     merge_failed(rg["failed"])
            rd = claim_debris(c, d_try, unconfirmed_debris); counts["debrisCount"] += len(rd["claimed"]); settle(d_try, rd["failed"]); merge_failed(rd["failed"])
            rl = claim_lottery(c, l_try);  counts["lotteryCount"] += len(rl["claimed"]); settle(l_try, rl["failed"]); merge_failed(rl["failed"])
            empty_streak = 0
            last_claim = time.time()

        if not poll:
            conclusion = ("⚠️ 未领净 %d 项（补领任务会再试）" % len(failed_map)) if failed_map else "✅ 已领取一轮"
            break
        wait = waits_ms[max(0, min(empty_streak - 1, len(waits_ms) - 1))]
        if (time.time() - start) * 1000 + wait > max_sec * 1000:
            conclusion = "⏰ 到领取窗口上限，结束复查"
            break
        time.sleep(wait / 1000.0)

    # 未确认项计入 failed_map，避免漏报
    for x in unconfirmed_debris.values():
        failed_map.setdefault(x.get("id"), x)

    if conclusion:
        log("[极氪] " + conclusion)
    if deferred_note:
        log("[极氪] ⏳ " + deferred_note)
    counts["failed"] = list(failed_map.values())
    counts["deferredEnergy"] = deferred_note
    return counts


def resolve_steps(text):
    text = (text or "").strip()
    if re.match(r"^(off|0|no|false)$", text, re.I):
        return 0
    m = re.match(r"^(\d+)\s*-\s*(\d+)$", text)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if a > 0 and b >= a:
            return rand_int(a, b)
    if re.match(r"^\d+$", text):
        n = int(text)
        if n > 0:
            return n
    return rand_int(5000, 20000)


def get_appver():
    try:
        status, text = http_request("https://itunes.apple.com/cn/lookup?id=%d" % APP_ID, "GET", {}, None, 8)
        j = json.loads(text)
        results = j.get("results") or []
        if results and results[0].get("version"):
            return results[0]["version"]
    except Exception:
        pass
    return DEFAULT_APPVER


def run(token, mode="all", steps_raw="", poll=False, appver="", tag="", notify_url="", walk_threshold_raw=""):
    token = clean_token(token)
    if not token:
        log("[极氪] ❌ Token 无效或缺失")
        return False
    info = parse_token(token)
    if not info["deviceId"]:
        log("[极氪] ❌ JWT 里没有设备 ID，Token 可能不完整")
        return False
    if info["exp"] and info["exp"] <= time.time() * 1000:
        log("[极氪] ❌ Token 已过期，请重新抓包")
        return False
    if not appver:
        appver = get_appver()

    label = ("（%s）" % tag) if tag else ""
    log("[极氪] %s | 账号: %s | 客户端: Python" % (now_cst(), info["accountId"]))
    log("[极氪] 签发平台: %s | Token 剩余 %d 天" % (info["sourcePlatform"] or "未知", info["daysLeft"]))
    if info["daysLeft"] < 7:
        log("[极氪] ⚠️ Token 即将过期，请尽快更新")

    c = Client(token, appver)
    steps = resolve_steps(steps_raw)
    wth = walk_threshold(walk_threshold_raw)
    success = True
    result = {"debrisCount": 0, "lotteryCount": 0, "walkVal": 0, "integralVal": 0}
    try:
        if mode in ("all", "sign"):
            if not sign_in(c):
                return False
            if steps:
                time.sleep(rand_int(1200, 2200) / 1000.0)
                sync_walk(c, steps)
            time.sleep(rand_int(1200, 2200) / 1000.0)
            do_tasks(c)
        if mode in ("all", "claim"):
            time.sleep(rand_int(2000, 3500) / 1000.0)
            result = claim_all(c, poll=poll, walk_threshold=wth)
        if mode in ("all", "sign"):
            tasks = get_tasks(c)
            if tasks:
                log("[极氪] 📋 任务: " + "  ".join(
                    ("✅" if task_done(t) else "⏳") + " " + str(t.get("name")) for t in tasks))
            walk_task = next((t for t in tasks if t.get("name") == TASK_WALK), None)
            if steps and walk_task and not task_done(walk_task) and mode == "all":
                log("[极氪] 🔁 「步行3000步」未达标：补报步数后重新扫描")
                sync_walk(c, steps)
                again = claim_all(c, poll=poll, settle_sec=120, walk_threshold=wth)
                for k in ("debrisCount", "lotteryCount", "walkVal", "integralVal"):
                    result[k] = result.get(k, 0) + again.get(k, 0)
    except AuthDead as e:
        log("[极氪] ⛔ " + str(e))
        return False
    except Exception as e:
        log("[极氪] ⛔ 执行异常: %s" % e)
        return False

    failed = result.get("failed") or []
    log("[极氪] 🏁 本次领取: 碎片 %s 个, 七日奖励 %s 个, 能量球 +%s, 极值 +%s" % (
        result.get("debrisCount", 0), result.get("lotteryCount", 0),
        result.get("walkVal", 0), result.get("integralVal", 0)))
    if failed:
        log("[极氪] ⚠️ 未领净 %d 项（补领任务会再试）" % len(failed))
    else:
        log("[极氪] 🎉 全部完成！")

    if notify_url:
        try:
            payload = json.dumps({"msgtype": "text", "text": {"content": "极氪签到%s: %s" % (
                label, "成功" if success and not failed else "有异常")}}).encode("utf-8")
            req = urllib.request.Request(notify_url, data=payload, headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=8).close()
        except Exception:
            pass
    return success and not failed


# ---------------- 离线自测 ----------------

def selftest():
    print("== 离线自测 ==")
    # 1) 签名等价性：与 JS 版 [secret,nonce,ts].sort().join('') 的 SHA1 对照
    secret, nonce, ts = SECRET, "abcdefghijklmno", "1763289600000"
    expect = sha1_hex("".join(sorted([secret, nonce, ts])))
    assert expect == hashlib.sha1("".join(sorted([secret, nonce, ts])).encode()).hexdigest()
    print("[ok] 签名算法 SHA1 等价")

    # 2) base64 6 层
    s = encode_step_secret(20000)
    expect = "20000_salt"
    for _ in range(6):
        expect = base64.b64encode(expect.encode()).decode()
    assert s == expect
    print("[ok] 步数 secret 6 层 base64")

    # 3) JWT 解析（构造含 accountId + deviceId 的 payload）
    payload = {"exp": int(time.time()) + 86400 * 30, "sub": {"accountInfoDTO": {"accountId": "12345678901"},
               "accountLoginInfoDTO": {"lastLoginDeviceId": "dev-abc", "platform": "IOS"}}}
    jwt = "eyJhbGciOiJIUzI1NiJ9." + base64.urlsafe_b64encode(
        json.dumps(payload).encode()).decode().rstrip("=") + ".sig"
    info = parse_token("Bearer " + jwt)
    assert info["accountId"] == "12345678901" and info["deviceId"] == "dev-abc", info
    print("[ok] JWT 解析 accountId/deviceId/platform")

    # 4) 大整数字符串化
    d = parse_json_exact('{"id":1234567890123456789,"code":"000000"}')
    assert d["id"] == "1234567890123456789"
    print("[ok] 大整数 ID 字符串化")

    # 5) 请求头完整性
    h = headers("Bearer eyJ.x.y", "4.9.33", "dev-abc", "IOS", API["signIn"], "POST")
    for key in ("Authorization", "x_ca_sign", "x_ca_nonce", "device_id", "app_code", "User-Agent"):
        assert key in h, key
    assert "x_gray_code" not in h and "riskVersion" not in h
    h2 = headers("Bearer eyJ.x.y", "4.9.33", "dev-abc", "IOS", API["claimDebris"], "POST")
    assert "riskVersion" in h2
    print("[ok] 请求头构造与分支规则")

    # 6) 步数解析
    assert resolve_steps("off") == 0 and resolve_steps("20000") == 20000
    assert 1000 <= resolve_steps("1000-2000") <= 2000
    print("[ok] 步数参数解析")

    # 7) 认证失效识别
    assert is_auth_dead(200, {"code": "000009"}) and is_auth_dead(401, {})
    assert not is_auth_dead(200, {"code": "000000"})
    print("[ok] 认证失效识别")

    # 8) 能量球积攒：只选「达标且超出最少」的一组
    balls = [{"id": "a", "val": 300}, {"id": "b", "val": 500},
             {"id": "c", "val": 900}, {"id": "d", "val": 1200}]
    sel = select_walk_balls(balls, 2000)
    assert sum(x["val"] for x in sel) >= 2000, sel
    assert sum(x["val"] for x in sel) == 2000, [x["val"] for x in sel]  # 900+1100? 实际最优应恰为2000或最小超出
    # 凑不够时不领
    assert select_walk_balls([{"id": "a", "val": 300}], 2000) == []
    # 关闭门槛=全领
    assert len(select_walk_balls(balls, 0)) == 4
    # 数据异常 -> None
    assert select_walk_balls([{"id": "a", "val": "abc"}], 2000) is None
    print("[ok] 能量球积攒选组")

    # 9) 减碳任务状态
    assert carbon_task_state([{"name": "减碳2000g", "taskTakeDTO": {"currentComplete": 2000, "maxCompleteLimit": 2000}}]) == "done"
    assert carbon_task_state([{"name": "减碳2000g", "taskTakeDTO": {"currentComplete": 500, "maxCompleteLimit": 2000}}]) == "pending"
    assert carbon_task_state([{"name": "减碳2000g", "taskTakeDTO": {}}]) == "unknown"
    assert carbon_task_state([]) == "unknown"
    print("[ok] 减碳任务状态判定")

    # 10) 门槛参数解析
    assert walk_threshold("") == 0 and walk_threshold("0") == 0      # v3.5.1：默认关闭积攒
    assert walk_threshold("off") == 0 and walk_threshold("3000") == 3000
    assert walk_threshold("abc") == 0 and walk_threshold("99999") == 0
    print("[ok] 门槛参数解析")

    # 11) 碎片未确认保护：批量响应长度不匹配 -> 全部标记未确认且不重试
    class _FakeClient(object):
        def __init__(self, resp):
            self.resp, self.calls = resp, 0
        def post(self, path, body=None):
            self.calls += 1
            return self.resp
    items = [{"id": "1", "eventCode": "e1"}, {"id": "2", "eventCode": "e2"}]
    unc = {}
    fc = _FakeClient({"code": "000000", "data": [{"success": True}]})   # 长度 1 != 2
    r = claim_debris(fc, items, unc)
    assert r["claimed"] == [] and len(r["failed"]) == 2 and len(unc) == 2 and fc.calls == 1, (r, fc.calls)
    print("[ok] 碎片未确认保护（不重复提交）")
    print("== 全部通过 ==")


def main():
    p = argparse.ArgumentParser(description="极氪每日签到 Python 版")
    p.add_argument("--token", default=os.environ.get("ZEEKR_TOKEN", ""))
    p.add_argument("--token-file", default=os.environ.get("ZEEKR_TOKEN_FILE", ""))
    p.add_argument("--mode", default=os.environ.get("ZEEKR_MODE", "all"), choices=("all", "sign", "claim"))
    p.add_argument("--steps", default=os.environ.get("ZEEKR_STEPS", ""), help="步数/范围/off，默认 5000-20000")
    p.add_argument("--poll", action="store_true", default=os.environ.get("ZEEKR_POLL", "0") == "1")
    p.add_argument("--appver", default=os.environ.get("ZEEKR_APPVER", ""))
    p.add_argument("--tag", default=os.environ.get("ZEEKR_TAG", ""))
    p.add_argument("--notify-url", default=os.environ.get("ZEEKR_NOTIFY_URL", ""))
    p.add_argument("--walk-threshold", default=os.environ.get("ZEEKR_WALKTHRESHOLD", ""),
                   help="能量球积攒门槛(g)，默认0=全部领取；设 2000 等值可开启积攒")
    p.add_argument("--selftest", action="store_true")
    a = p.parse_args()

    if a.selftest:
        selftest()
        return 0
    token = a.token
    if a.token_file:
        try:
            with open(a.token_file, "r") as f:
                token = f.read().strip()
        except Exception as e:
            log("[极氪] ❌ 读取 token 文件失败: %s" % e)
            return 2
    ok = run(token, a.mode, a.steps, a.poll, a.appver, a.tag, a.notify_url, a.walk_threshold)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
