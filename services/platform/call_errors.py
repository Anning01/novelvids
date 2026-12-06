"""Read a Cat API diagnostic without translating it or interpreting business codes."""
import json
import re

import httpx


def response_error_body(response: httpx.Response):
    try:
        return response.json()
    except (ValueError, RecursionError):
        mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        if mime == "text/plain":
            return response.text
        if not mime and b"\x00" not in response.content:
            try:
                return response.content.decode("utf-8")
            except UnicodeDecodeError:
                return None
        return None


def platform_error_text(payload, *, secret="", status=None, request_id=None):
    root = payload if isinstance(payload, dict) else {}
    messages = []
    codes = []
    params = []

    def collect(node, depth=0):
        if depth > 16:
            return
        if isinstance(node, list):
            for child in node:
                collect(child, depth + 1)
            return
        if isinstance(node, str):
            if node.lstrip().startswith(("{", "[{")):
                try:
                    nested = json.loads(node)
                except (ValueError, RecursionError):
                    return
                collect(nested, depth + 1)
                return
            if re.match(r"\s*(?:<!doctype|<(?:html|body|head|script|pre)\b|Traceback \(most recent)", node, re.I):
                return
            if node.strip().lower() not in {"", "ok", "success"} and node not in messages:
                messages.append(node)
            return
        if not isinstance(node, dict):
            return
        # Do not walk arbitrary inputs, transcripts, stack traces, or request metadata.
        metadata = node.get("metadata")
        if isinstance(metadata, dict):
            raw = metadata.get("raw")
            if isinstance(raw, str) and raw.lstrip().startswith("{"):
                try:
                    wrapped = json.loads(raw)
                except (ValueError, RecursionError):
                    wrapped = None
                if isinstance(wrapped, dict):
                    collect(wrapped.get("error") or wrapped.get("errors"), depth+1)
            collect(metadata.get("error"), depth+1)
        for key in ("error", "errors"):
            collect(node.get(key), depth+1)
        if isinstance(node.get("param"), str) and re.fullmatch(r"[A-Za-z][\w.\[\]-]{0,119}", node["param"], flags=re.ASCII):
            params.append(node["param"])
        for key in ("code", "error_code", "status_code"):
            code = node.get(key)
            if isinstance(code, (str,int)) and str(code).lower() not in {"ok","success","0","200"}:
                codes.append(code)
                break
        primary = next((node[k] for k in ("message_zh_cn", "message_zh", "zh-CN", "zh_CN", "zh-Hans", "zh")
                        if isinstance(node.get(k), str) and node[k].strip()), None)
        if primary:
            collect(primary, depth + 1)
        for key in ("message", "msg", "error_message", "error_msg", "fail_reason", "failure_reason",
                    "reason", "detail", "details", "description", "violations", "fieldViolations", "field_violations",
                    "cause", "status_msg", "en", "en-US", "en-GB"):
            if not (primary and key in {"message", "msg", "en", "en-US", "en-GB"}):
                collect(node.get(key), depth + 1)
        for key in ("data", "output", "task", "response", "result", "choices", "base_resp"):
            value = node.get(key)
            for entry in value if isinstance(value, list) else [value]:
                if isinstance(entry, dict):
                    # A successful choice may contain an assistant's text. Select only diagnostics.
                    collect({k:entry[k] for k in ("error", "errors", "error_code", "error_message", "error_msg",
                                                  "fail_reason", "failure_reason", "status_msg")
                             if k in entry}, depth+1)

    collect(payload)
    body = "\n".join(messages) or "上游未提供具体错误原因。"
    if secret:
        body = body.replace(secret, "[已隐去]")
    body = re.sub(r"https?://[^\s，。；<>\"']+|data:[^\s，。；<>\"']+", "[地址已隐去]", body, flags=re.I)
    body = re.sub(r"\bBearer[ \t]+[\w.=/+-]+", "Bearer [已隐去]", body, flags=re.I)
    body = re.sub(r"\b(?:(?:sk|ark|secret)[_-]|nv_|cat-(?:key|sk|secret)[_-])[\w.-]+", "[已隐去]", body, flags=re.I)
    code = codes[0] if codes else None
    error = root.get("error")
    trace = request_id or (error.get("request_id") if isinstance(error, dict) else None) or root.get("request_id")
    parts = []
    for label, value in (("error_code", code), ("request_id", trace)):
        if (isinstance(value, (str, int)) and re.fullmatch(r"[\w.-]{1,120}", str(value), flags=re.ASCII)
                and not re.match(r"(?:(?:sk|ark|secret)[_-]|nv_|cat-(?:key|sk|secret)[_-])", str(value), re.I)
                and not (secret and secret in str(value))):
            parts.append(f"{label}={value}")
    if params and not (secret and secret in params[0]):
        parts.append(f"param={params[0]}")
    if isinstance(status, int) and 400 <= status < 600:
        parts.append(f"HTTP {status}")
    return body + ("\n\n" + "\n".join(parts) if parts else "")
