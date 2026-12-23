# zeekr-checkin-py

极氪 App 每日签到 / 步数上报 / 任务 / 领奖的 Python 移植版。服务端直调官方 H5 接口，不依赖手机 App 常驻，单文件、零第三方依赖（Python 3.6+）。

- 逻辑来源：[m20104600/zeekr-checkin](https://github.com/m20104600/zeekr-checkin)（MIT），移植基准 v3.3.8，已同步到 v3.5.1 的实质变更（碎片领取「未确认」保护、能量球积攒逻辑，默认关闭积攒）。
- 移植实现：**由 DeepSeek-V4.1-Flash 编写**。
- 仅供个人学习与自用。

## 文件

| 文件 | 说明 |
|---|---|
| `zeekr_checkin.py` | 签到主脚本 |
| `zeekr_token_capture.py` | mitmproxy 插件，抓 iPhone 极氪 App 的 `Authorization` Token |
| `LICENSE` | MIT（上游版权声明保留） |

## 功能

签到、连续签到识别、步数上报（6 层 base64 混淆，默认 5000–20000 随机）、阅读文章、每周点赞、领取碎片 / 能量球 / 极值 / 七日奖励、延迟入账补领（`--poll`）、Token 失效识别（401/403/`000009`）。

## 用法

```bash
# 离线自测（不发请求）
python3 zeekr_checkin.py --selftest

# 全流程
python3 zeekr_checkin.py --token 'Bearer eyJ...'
python3 zeekr_checkin.py --token-file /path/to/token.txt

# 只签到+任务 / 只领取
python3 zeekr_checkin.py --mode sign   --token-file token.txt
python3 zeekr_checkin.py --mode claim  --token-file token.txt
```

### 参数

| 参数 | 环境变量 | 默认 | 说明 |
|---|---|---|---|
| `--token` | `ZEEKR_TOKEN` | — | 完整 `Bearer <JWT>` |
| `--token-file` | `ZEEKR_TOKEN_FILE` | — | 从文件读 Token |
| `--mode` | `ZEEKR_MODE` | `all` | `all` / `sign` / `claim` |
| `--steps` | `ZEEKR_STEPS` | 5000–20000 | 步数、范围 `a-b`、或 `off` |
| `--poll` | `ZEEKR_POLL=1` | 关 | 领取阶段轮询到领完（耗时数分钟） |
| `--walk-threshold` | `ZEEKR_WALKTHRESHOLD` | `0` | 能量球积攒门槛(g)，0=全领；2000 可开启积攒 |
| `--appver` | `ZEEKR_APPVER` | 查 iTunes | 指定 App 版本号跳过查询 |
| `--tag` | `ZEEKR_TAG` | — | 通知场次标签 |
| `--notify-url` | `ZEEKR_NOTIFY_URL` | — | 可选 webhook（企业微信格式） |

## 定时运行

cron + 容器（容器内自带 Python，无需宿主机装环境）：

```cron
10 4 * * * docker run --rm -v /opt/zeekr-checkin/zeekr_checkin.py:/app/z.py:ro \
  -v /opt/zeekr-checkin/token.txt:/app/token.txt:ro -e TZ=Asia/Shanghai \
  python:3.12-slim-bookworm python3 /app/z.py --token-file /app/token.txt
20 4 * * * docker run --rm -v /opt/zeekr-checkin/zeekr_checkin.py:/app/z.py:ro \
  -v /opt/zeekr-checkin/token.txt:/app/token.txt:ro -e TZ=Asia/Shanghai \
  python:3.12-slim-bookworm python3 /app/z.py --token-file /app/token.txt --mode claim
```

（主跑 + 10 分钟后只领取一轮，收延迟入账的奖励。）

## Token 获取

Token 是登录时签发的 JWT，有效期一年；续期必须 App 退出登录后重新登录再抓。

**iPhone 抓包（Stream）**：App Store 装 Stream → HTTPS 抓包 → 安装证书并在
「设置 → 通用 → 关于本机 → 证书信任设置」开启完全信任 → 打开极氪 App 触发请求 →
找 `api-gw-toc.zeekrlife.com` 带路径的请求 → 复制请求头 `Authorization`（`Bearer eyJ...` 三段）。

**Mac 用 mitmproxy**：`mitmdump -s zeekr_token_capture.py --listen-port 8888`，手机上配代理并信任证书，抓到后写入 `~/zeekr-token.txt`。

把 Token 存文件（权限 600），不要写进脚本、不要提交到仓库。

## 免责声明

- 仅使用你自己账号的 Token，不保存账号密码，不执行短信登录。
- 非官方工具，接口或签名算法可能随官方调整失效；使用风险自负。
- 源码内 `SECRET` 是上游 MIT 仓库公开的 H5 前端固定签名 key，非个人凭据。
