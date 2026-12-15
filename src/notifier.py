"""v3.3.0 · 日更战报通知中心（桌面轻量通知 + 多平台 Webhook）。

安全与构建纯净性红线：
1. 顶层仅导入 Python 标准库与 ``.config``（轻依赖）。
2. Webhook URL 属于敏感凭证，统一从环境变量 ``LEXIPRESS_WEBHOOK_URL``（``.env``）读取，
   绝不写入 ``settings.yaml``，也绝不入整库备份包。
3. 严格防 SSRF：仅允许 ``https://`` 公开域名或明确回环测试地址（``http://127.0.0.1`` /
   ``http://localhost``）；拒绝 ``file://``、凭据嵌入、私有内网网段与链路本地地址。
4. 支持 ``transport`` 与 ``desktop_runner`` 依赖注入，单元测试 100% 离线可测。
"""

from __future__ import annotations

import ipaddress
import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Sequence

from .config import Settings, load_settings

VALID_PROVIDERS = ("generic", "feishu", "dingtalk", "wecom", "telegram")
WEBHOOK_ENV_KEY = "LEXIPRESS_WEBHOOK_URL"

TransportFn = Callable[[str, dict[str, Any], float], tuple[int, str]]
DesktopRunnerFn = Callable[[Sequence[str]], tuple[int, str, str]]


def validate_webhook_url(url: str) -> str:
    """校验 Webhook URL：仅允许 https:// 公网地址或本地回环测试地址。"""

    clean = str(url or "").strip()
    if not clean:
        raise ValueError("Webhook URL 不能为空")
    parsed = urllib.parse.urlsplit(clean)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").strip().lower()
    if scheme not in ("https", "http") or not host:
        raise ValueError("Webhook URL 必须为合法的 https:// 地址")
    if parsed.username or parsed.password:
        raise ValueError("Webhook URL 禁止包含内嵌用户名或密码")

    # 允许本机回环 http/https（便于本地联调与自动化测试）
    if host in ("localhost", "127.0.0.1", "::1"):
        return clean

    if scheme != "https":
        raise ValueError("公网 Webhook 必须使用 https:// 协议")

    # 拒绝内网/保留/链路本地 IP，防止 SSRF
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise ValueError(f"Webhook URL 禁止指向私有或保留网段：{host}")
    elif host.endswith(".local") or host.endswith(".internal"):
        raise ValueError(f"Webhook URL 禁止指向内网域名：{host}")

    return clean


def mask_webhook_url(url: str) -> str:
    """脱敏展示 Webhook URL（仅保留 scheme://host + 末尾 4 字符）。"""

    clean = str(url or "").strip()
    if not clean:
        return ""
    parsed = urllib.parse.urlsplit(clean)
    prefix = f"{parsed.scheme}://{parsed.netloc}/" if parsed.scheme and parsed.netloc else ""
    tail = clean[-4:] if len(clean) >= 8 else ""
    return f"{prefix}***{tail}" if prefix else "***"


def format_daily_summary(report: dict[str, Any]) -> tuple[str, str]:
    """把 Daily Autopilot 运行报告格式化为简洁标题 + 多行摘要。"""

    rep = report if isinstance(report, dict) else {}
    today = str(rep.get("date") or "")
    ok = bool(rep.get("ok", True))
    pub_count = int(rep.get("published_count") or 0)
    duration = rep.get("duration_sec") or 0
    selected = rep.get("selected_creator_article") or {}
    sel_title = str(selected.get("title") or rep.get("creator_article_title") or "未生成")
    pack_dir = str(rep.get("pack_dir") or "")
    warnings = list(rep.get("warnings") or [])
    err = str(rep.get("error") or "")

    status_tag = "完成" if ok and not warnings else ("部分告警" if ok else "失败")
    title = f"LexiPress 日更战报（{today} · {status_tag}）"
    lines = [
        f"日期：{today}",
        f"上线篇数：{pub_count} 篇 · 耗时：{duration}s",
        f"小红书精选：{sel_title}",
    ]
    if pack_dir:
        lines.append(f"素材目录：{pack_dir}")
    if err:
        lines.append(f"错误：{err}")
    if warnings:
        lines.append(f"告警（{len(warnings)}）：" + "；".join(str(w) for w in warnings[:3]))
    return title, "\n".join(lines)


def build_webhook_payload(
    provider: str,
    title: str,
    message: str,
    *,
    report: dict[str, Any] | None = None,
    url: str = "",
) -> dict[str, Any]:
    """按目标平台构造合规 Webhook JSON 请求体。"""

    prov = str(provider or "generic").strip().lower()
    if prov not in VALID_PROVIDERS:
        prov = "generic"

    if prov == "feishu":
        return {
            "msg_type": "text",
            "content": {"text": f"{title}\n{message}"},
        }
    if prov == "dingtalk":
        return {
            "msgtype": "markdown",
            "markdown": {
                "title": title,
                "text": f"### {title}\n\n" + message.replace("\n", "\n\n"),
            },
        }
    if prov == "wecom":
        return {
            "msgtype": "markdown",
            "markdown": {"content": f"**{title}**\n{message}"},
        }
    if prov == "telegram":
        parsed = urllib.parse.urlsplit(url or "")
        qs = urllib.parse.parse_qs(parsed.query)
        chat_id = (qs.get("chat_id") or [""])[0]
        body: dict[str, Any] = {"text": f"{title}\n\n{message}"}
        if chat_id:
            body["chat_id"] = chat_id
        return body

    return {
        "event": "lexipress.daily_run",
        "title": title,
        "message": message,
        "report": report or {},
    }


def _default_transport(url: str, payload: dict[str, Any], timeout: float) -> tuple[int, str]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "LexiPress-Notifier/3.3",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(2048).decode("utf-8", errors="replace")
            return int(getattr(resp, "status", 200)), raw
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read(1024).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
        return int(exc.code), raw


def send_webhook_notification(
    url: str,
    *,
    provider: str = "generic",
    title: str,
    message: str,
    report: dict[str, Any] | None = None,
    timeout: float = 10.0,
    transport: TransportFn | None = None,
) -> dict[str, Any]:
    """发送 Webhook 通知（带 URL 安全校验与状态回传）。"""

    clean_url = validate_webhook_url(url)
    payload = build_webhook_payload(provider, title, message, report=report, url=clean_url)
    send = transport or _default_transport
    try:
        status, body = send(clean_url, payload, timeout)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "provider": provider,
            "status_code": 0,
            "error": str(exc),
        }

    ok = 200 <= int(status) < 300
    return {
        "ok": ok,
        "provider": provider,
        "status_code": int(status),
        "response_preview": (body or "")[:240],
        "error": "" if ok else f"HTTP {status}: {(body or '')[:160]}",
    }


def send_desktop_notification(
    title: str,
    message: str,
    *,
    runner: DesktopRunnerFn | None = None,
) -> dict[str, Any]:
    """发送 Windows 轻量桌面气泡通知（零第三方依赖，失败静默降级）。"""

    if os.name != "nt" and runner is None:
        return {"ok": False, "skipped": True, "reason": "non-windows"}

    safe_title = str(title or "LexiPress").replace("'", " ").replace("\n", " ")[:80]
    safe_msg = str(message or "").replace("'", " ").replace("\r", " ").replace("\n", " | ")[:220]
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$n = New-Object System.Windows.Forms.NotifyIcon;"
        "$n.Icon = [System.Drawing.SystemIcons]::Information;"
        "$n.Visible = $true;"
        f"$n.ShowBalloonTip(5000, '{safe_title}', '{safe_msg}', [System.Windows.Forms.ToolTipIcon]::Info);"
        "Start-Sleep -Milliseconds 300;"
        "$n.Dispose()"
    )
    argv = ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script]
    try:
        if runner is not None:
            code, _out, err = runner(argv)
        else:
            completed = subprocess.run(
                argv,
                shell=False,
                capture_output=True,
                text=True,
                timeout=8,
            )
            code, err = completed.returncode, completed.stderr or ""
        return {"ok": code == 0, "error": "" if code == 0 else err.strip()[:200]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def notify_daily_run(
    report: dict[str, Any],
    settings: Settings | None = None,
    *,
    webhook_url: str | None = None,
    transport: TransportFn | None = None,
    desktop_runner: DesktopRunnerFn | None = None,
) -> dict[str, Any]:
    """按 `settings.autopilot` 配置分派桌面通知与 Webhook 战报。"""

    cfg = settings or load_settings()
    ap = cfg.autopilot
    title, message = format_daily_summary(report)
    result: dict[str, Any] = {
        "status": "skipped",
        "desktop": {"skipped": True},
        "webhook": {"skipped": True},
    }

    sent_any = False
    failed_any = False

    if ap.notify_desktop:
        d_res = send_desktop_notification(title, message, runner=desktop_runner)
        result["desktop"] = d_res
        if d_res.get("ok"):
            sent_any = True
        elif not d_res.get("skipped"):
            failed_any = True

    raw_url = os.getenv(WEBHOOK_ENV_KEY, "") if webhook_url is None else webhook_url
    if ap.notify_webhook and str(raw_url or "").strip():
        try:
            w_res = send_webhook_notification(
                raw_url,
                provider=ap.webhook_provider,
                title=title,
                message=message,
                report=report,
                transport=transport,
            )
        except Exception as exc:  # noqa: BLE001
            w_res = {"ok": False, "error": str(exc)}
        result["webhook"] = w_res
        if w_res.get("ok"):
            sent_any = True
        else:
            failed_any = True

    if sent_any and not failed_any:
        result["status"] = "sent"
    elif sent_any and failed_any:
        result["status"] = "partial"
    elif failed_any:
        result["status"] = "failed"
    return result
