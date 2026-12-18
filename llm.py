"""Minimal OpenAI-compatible chat client with streaming, cancellation and retries."""
from __future__ import annotations

import codecs
import json
import re
import time
import uuid
from urllib.parse import urlsplit

import requests

import settings as settings_mod


class LLMError(Exception):
    def __init__(self, message: str, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.message = message
        self.status = status
        self.retryable = retryable


class CanceledError(Exception):
    pass


# OpenCode Go asks clients to identify a stable session per conversation.  A
# process-stable ID is sufficient for this local single-user app.
_OPENCODE_SESSION_ID = "pw-" + uuid.uuid4().hex


def chat_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return ""
    if base.endswith("/chat/completions"):
        return base
    parts = urlsplit(base)
    path = parts.path.rstrip("/")
    if path in ("", "/"):
        return base + "/v1/chat/completions"
    return base + "/chat/completions"


def _prepare(settings: dict) -> tuple[str, dict, str]:
    if not settings_mod.is_configured(settings):
        if not (settings.get("base_url") or "").strip() or not (settings.get("model") or "").strip():
            raise LLMError("尚未完成模型配置：请先在「设置」中填写 API Base URL 与模型名称。")
        raise LLMError("尚未配置模型 API Key：请在「设置」中填写密钥后重试。")
    url = chat_url(settings.get("base_url", ""))
    if not url.startswith(("http://", "https://")):
        raise LLMError("API Base URL 格式无效，应以 http:// 或 https:// 开头。")
    model = (settings.get("model") or "").strip()
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream, application/json",
        "User-Agent": "PaperWeave/1.0",
    }
    key = (settings.get("api_key") or "").strip()
    if key:
        headers["Authorization"] = "Bearer " + key
    if "openrouter.ai" in url:
        headers.setdefault("HTTP-Referer", "http://localhost")
        headers.setdefault("X-Title", "PaperWeave")
    if "opencode.ai/inference/go" in url:
        headers["x-opencode-session"] = _OPENCODE_SESSION_ID
    return url, headers, model


def _extract_message_content(obj: dict) -> str:
    try:
        choices = obj.get("choices") or []
        if not choices:
            return ""
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif isinstance(item, str):
                    parts.append(item)
            return "".join(parts)
        if isinstance(choices[0].get("text"), str):
            return choices[0]["text"]
    except Exception:
        pass
    return ""


def _response_charset(resp) -> str:
    """Pick the response character set without requests' ISO-8859-1 default.

    Many OpenAI-compatible gateways send `Content-Type: text/event-stream`
    without a charset.  requests then assumes ISO-8859-1 and turns UTF-8
    Chinese into mojibake such as "â\\x88\\x92" / "æ\\x9c\\xaa".  JSON and SSE
    payloads are UTF-8 unless the server explicitly declares otherwise.
    """
    ctype = resp.headers.get("Content-Type") or ""
    match = re.search(r"charset\s*=\s*['\"]?([\w.-]+)", ctype, re.IGNORECASE)
    if match:
        try:
            return codecs.lookup(match.group(1)).name
        except LookupError:
            pass
    return "utf-8"


def _response_json(resp):
    raw = resp.content or b""
    enc = _response_charset(resp)
    last_exc: Exception | None = None
    for candidate in dict.fromkeys((enc, "utf-8-sig", "utf-8")):
        try:
            return json.loads(raw.decode(candidate))
        except (UnicodeDecodeError, ValueError) as exc:
            last_exc = exc
    raise ValueError("invalid JSON response") from last_exc


def _http_error(resp, model: str) -> LLMError:
    status = int(resp.status_code)
    if status in (401, 403):
        msg = "API Key 无效或没有访问权限（HTTP %d）。请检查密钥与所选模型服务商是否匹配。" % status
    elif status == 404:
        msg = "接口地址或模型名称不存在（HTTP 404）。请检查 Base URL（通常以 /v1 结尾）与模型名称「%s」。" % model
    elif status == 429:
        msg = "请求过于频繁或账户额度不足（HTTP 429）。请稍后重试，或降低并行翻译数。"
    elif status in (400, 422):
        msg = "模型服务拒绝了请求（HTTP %d），请检查模型名称与参数。" % status
    elif status >= 500:
        msg = "模型服务暂时不可用（HTTP %d），请稍后重试。" % status
    else:
        msg = "模型请求失败（HTTP %d）。请检查接口地址及服务配置。" % status
    return LLMError(msg, status=status, retryable=status in (408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524))


def _post(url: str, headers: dict, payload: dict, timeout, stream: bool, cancel=None):
    try:
        if cancel is not None and cancel.is_set():
            raise CanceledError()
        response = requests.post(url, headers=headers, json=payload, timeout=timeout, stream=stream,
                                 allow_redirects=False)
        if 300 <= response.status_code < 400:
            response.close()
            raise LLMError("模型地址发生重定向。为保护稿件，请填写最终 API 地址。")
        return response
    except CanceledError:
        raise
    except requests.exceptions.Timeout as exc:
        raise LLMError("连接模型服务超时。请检查网络、代理设置或 Base URL 是否可达。", retryable=True) from exc
    except requests.exceptions.SSLError as exc:
        raise LLMError("与模型服务的 TLS/SSL 连接失败，请检查 Base URL 或网络代理。") from exc
    except requests.exceptions.ConnectionError as exc:
        raise LLMError("无法连接模型服务。请检查 Base URL、网络或代理设置是否可用。", retryable=True) from exc
    except requests.exceptions.RequestException as exc:
        raise LLMError("请求模型服务失败，请检查服务配置。", retryable=True) from exc


def _content_of_chunk(obj: dict) -> str:
    choices = obj.get("choices") or []
    if not choices:
        return ""
    choice = choices[0]
    delta = choice.get("delta")
    if isinstance(delta, dict):
        content = delta.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            out = []
            for item in content:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    out.append(item["text"])
                elif isinstance(item, str):
                    out.append(item)
            return "".join(out)
    # Some compatible servers ignore stream=True and return a full message.
    message = choice.get("message")
    if isinstance(message, dict) and isinstance(message.get("content"), str):
        return message["content"]
    if isinstance(choice.get("text"), str):
        return choice["text"]
    return ""


def _stream_attempt(url, headers, model, payload, timeout, cancel, on_delta):
    resp = _post(url, headers, payload, timeout, stream=True, cancel=cancel)
    chunks: list[str] = []
    try:
        if resp.status_code != 200:
            raise _http_error(resp, model)
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "application/json" in ctype and "event-stream" not in ctype:
            # Non-streaming JSON reply despite stream=True.
            try:
                data = _response_json(resp)
            except ValueError as exc:
                raise LLMError("模型返回了无法解析的响应。") from exc
            text = _extract_message_content(data) or _content_of_chunk(data)
            if not text:
                raise LLMError("模型返回了空内容。请检查模型名称，或稍后重试。", retryable=True)
            if on_delta:
                on_delta(text)
            return text
        encoding = _response_charset(resp)
        for raw_line in resp.iter_lines(decode_unicode=False):
            if cancel is not None and cancel.is_set():
                raise CanceledError()
            if raw_line is None:
                continue
            line = raw_line.decode(encoding, "replace") if isinstance(raw_line, bytes) else raw_line
            line = line.lstrip("\ufeff").strip()
            if not line or line.startswith(":"):
                continue
            if not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str in ("[DONE]", "DONE"):
                break
            try:
                obj = json.loads(data_str)
            except ValueError:
                continue
            if isinstance(obj, dict) and obj.get("error"):
                err = obj["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise LLMError("模型服务返回错误，请检查配置和额度。")
            piece = _content_of_chunk(obj)
            if piece:
                chunks.append(piece)
                if on_delta:
                    on_delta(piece)
    finally:
        resp.close()
    text = "".join(chunks)
    if not text.strip():
        raise LLMError("模型返回了空内容。请检查模型是否支持对话补全，或稍后重试。", retryable=True)
    return text


def complete(
    messages: list[dict],
    settings: dict,
    *,
    cancel=None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    on_delta=None,
    stream: bool = True,
) -> str:
    """Run a chat completion and return the assistant text.

    ``settings`` is the internal settings dict (with api_key).  Retries once on
    transient network/429/5xx errors only when no token was emitted yet.
    """
    url, headers, model = _prepare(settings)
    timeout_s = float(settings.get("request_timeout") or 90)
    timeout = (10.0, max(20.0, timeout_s))
    payload: dict = {
        "model": model,
        "messages": messages,
        "temperature": float(settings.get("temperature", 0.25) if temperature is None else temperature),
        "stream": bool(stream),
    }
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)

    if not stream:
        last_exc: LLMError | None = None
        for attempt in range(2):
            if cancel is not None and cancel.is_set():
                raise CanceledError()
            try:
                resp = _post(url, headers, payload, timeout, stream=False, cancel=cancel)
                try:
                    if resp.status_code != 200:
                        raise _http_error(resp, model)
                    try:
                        data = _response_json(resp)
                    except ValueError as exc:
                        raise LLMError("模型返回了无法解析的响应。") from exc
                    if isinstance(data, dict) and data.get("error") and not data.get("choices"):
                        err = data["error"]
                        raise LLMError("模型服务返回错误，请检查配置和额度。")
                    text = _extract_message_content(data) or _content_of_chunk(data)
                    if not (text or "").strip():
                        raise LLMError("模型返回了空内容。请检查模型名称，或稍后重试。", retryable=True)
                    if on_delta:
                        on_delta(text)
                    return text
                finally:
                    resp.close()
            except CanceledError:
                raise
            except LLMError as exc:
                last_exc = exc
                if attempt == 0 and exc.retryable:
                    time.sleep(0.8)
                    continue
                raise
        raise last_exc or LLMError("模型请求失败。")

    # Streaming path.
    payload["stream"] = True
    streamed = 0
    last_exc = None

    def wrapped_delta(piece: str):
        nonlocal streamed
        streamed += len(piece)
        if on_delta:
            on_delta(piece)

    for attempt in range(2):
        if cancel is not None and cancel.is_set():
            raise CanceledError()
        try:
            return _stream_attempt(url, headers, model, payload, timeout, cancel, wrapped_delta)
        except CanceledError:
            raise
        except LLMError as exc:
            last_exc = exc
            if attempt == 0 and exc.retryable and streamed == 0:
                time.sleep(0.8)
                continue
            raise
    raise last_exc or LLMError("模型请求失败。")
