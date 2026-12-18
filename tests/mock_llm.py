"""Deterministic mock OpenAI-compatible server for PaperWeave tests.

Run standalone:  python tests/mock_llm.py --port 5999
It implements POST /v1/chat/completions and /v1/models, supports streaming,
and returns predictable translations / rewrites / glossary JSON so the full
local app can be exercised without a real model.
"""
from __future__ import annotations

import argparse
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REQUESTS: list[dict] = []
_LOCK = threading.Lock()


def _extract_translation_target_and_source(user: str):
    m = re.search(r"【当前段落(?:（Markdown 表格）)?——请翻译为 ([^】]+)】\n([\s\S]*?)\n\n再次强调：", user)
    if not m:
        return None, None
    target = m.group(1).strip()
    source = m.group(2)
    return target, source


def _mock_translate_table(source: str, target: str) -> str:
    """Translate alphabetic cells with a deterministic suffix while keeping the grid."""
    out = []
    for ln in source.splitlines():
        s = ln.strip()
        if not s.startswith("|"):
            out.append(ln)
            continue
        raw_cells = s.strip("|").split("|")
        cells = []
        for c in raw_cells:
            t = c.strip()
            if re.fullmatch(r":?-{1,}:?", t):
                cells.append(t)
            elif re.search(r"[A-Za-z]", t):
                cells.append(t + ("（译）" if target == "简体中文" else " [EN]"))
            else:
                cells.append(t)
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def _extract_rewrite_source(user: str, system: str):
    m = re.search(r"【当前段落（请直接输出改写后的完整段落，语言不变）】\n([\s\S]*?)\n\n再次强调：", user)
    if not m:
        return None
    source = m.group(1)
    if "人工化强度" in user:
        if "深度人工化" in user:
            tag = "（深度人工化）"
        elif "轻度人工化" in user:
            tag = "（轻度人工化）"
        else:
            tag = "（标准人工化）"
    elif "自定义改写要求" in user:
        tag = "（按要求改写）"
    else:
        tag = "（润色）"
    if "目标语言：English" in system:
        mapping = {"（深度人工化）": " [deep humanized]", "（轻度人工化）": " [light humanized]", "（标准人工化）": " [humanized]", "（按要求改写）": " [custom rewritten]", "（润色）": " [polished]"}
        return source + mapping.get(tag, " [revised]")
    return source + tag


def build_reply(body: dict) -> tuple[int, dict | str]:
    messages = body.get("messages") or []
    system = next((m.get("content") or "" for m in messages if m.get("role") == "system"), "")
    user = next((m.get("content") or "" for m in reversed(messages) if m.get("role") == "user"), "")
    auth = body.get("_auth", "")
    if "connection test" in system.lower():
        return 200, {"choices": [{"message": {"role": "assistant", "content": "OK"}}]}
    if "学术术语抽取助手" in system:
        data = {
            "terms": [
                {"en": "evidence span", "zh": "证据片段", "note": "existing"},
                {"en": "audit protocol", "zh": "审计流程", "note": "mock"},
                {"en": "citation faithfulness", "zh": "引用忠实性", "note": "mock"},
                {"en": "adjudication round", "zh": "裁定轮次", "note": "mock"},
            ]
        }
        return 200, {"choices": [{"message": {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)}}]}
    if "学术双语翻译引擎" in system:
        target, source = _extract_translation_target_and_source(user)
        if source is None:
            return 500, {"error": {"message": "mock: could not locate current paragraph"}}
        if "[MOCK_ERROR]" in source:
            return 429, {"error": {"message": "mock rate limit for testing"}}
        if "[MOCK_TOKENS]" in source:
            # Deliberately drop protected tokens to exercise validation/retry.
            stripped = re.sub(r"\$[^$]*\$|\\cite\{[^}]*\}", "", source)
            return 200, {"choices": [{"message": {"role": "assistant", "content": "【中】" + stripped}}]}
        if source.lstrip().startswith("|"):
            text = _mock_translate_table(source, target)
        elif target == "简体中文":
            text = "【中文】" + source + "（测试译文）"
        else:
            text = "[EN] " + source + " [mock translation]"
        return 200, {"choices": [{"message": {"role": "assistant", "content": text}}]}
    if "资深学术编辑" in system:
        source = _extract_rewrite_source(user, system)
        if source is None:
            return 500, {"error": {"message": "mock: could not locate rewrite paragraph"}}
        if "[MOCK_ERROR]" in source:
            return 429, {"error": {"message": "mock rewrite rate limit"}}
        out = _extract_rewrite_source(user, system) + ("（测试）" if "目标语言：简体中文" in system else "")
        # Keep exactly one suffix
        if "目标语言：简体中文" in system and not out.endswith("（测试）"):
            out += "（测试）"
        if "目标语言：English" in system and not out.endswith(" [mock revised]"):
            out += " [mock revised]"
        return 200, {"choices": [{"message": {"role": "assistant", "content": out}}]}
    return 200, {"choices": [{"message": {"role": "assistant", "content": "OK"}}]}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep test output quiet
        pass

    def _json(self, status: int, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            self._json(200, {"object": "list", "data": [{"id": "mock-translator", "object": "model"}]})
            return
        if self.path.startswith("/__requests"):
            self._json(200, {"requests": REQUESTS[-50:]})
            return
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        if self.path.startswith("/__reset"):
            REQUESTS.clear()
            self._json(200, {"ok": True})
            return
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._json(404, {"error": {"message": "unknown endpoint " + self.path}})
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            self._json(400, {"error": {"message": "invalid json"}})
            return
        auth = self.headers.get("Authorization") or ""
        if not auth.startswith("Bearer ") or not auth[7:].strip():
            self._json(401, {"error": {"message": "missing api key"}})
            return
        with _LOCK:
            REQUESTS.append({"path": self.path, "body": body, "time": time.time()})
        status, result = build_reply(body)
        if status != 200:
            self._json(status, result)
            return
        content = result["choices"][0]["message"]["content"]
        if not body.get("stream"):
            self._json(200, {"id": "mock", "object": "chat.completion", "model": body.get("model", "mock-translator"), "choices": result["choices"]})
            return
        user = next((m.get("content") or "" for m in reversed(body.get("messages") or []) if m.get("role") == "user"), "")
        slow = "[MOCK_SLOW]" in user
        delay = 0.18 if slow else 0.006
        self.send_response(200)
        if body.get("model") == "mock-nocharset":
            # Mimic gateways that omit charset on text/event-stream.
            self.send_header("Content-Type", "text/event-stream")
        else:
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        # Proper HTTP/1.1 chunked framing: the client stops at the terminal 0-chunk
        # and does not depend on a TCP FIN, which Windows may turn into an RST.
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def send_chunk(payload: bytes):
            self.wfile.write(f"{len(payload):x}\r\n".encode("ascii") + payload + b"\r\n")
            self.wfile.flush()

        try:
            # Test connection calls stream=False, so content is translation/rewrite here.
            chunk_size = 8
            for idx in range(0, len(content), chunk_size):
                piece = content[idx : idx + chunk_size]
                chunk = {"id": "mock", "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]}
                send_chunk(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode("utf-8"))
                if slow:
                    time.sleep(delay)
            done = {"id": "mock", "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
            send_chunk(("data: " + json.dumps(done) + "\n\ndata: [DONE]\n\n").encode("utf-8"))
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            self.close_connection = True


def create_server(host: str = "127.0.0.1", port: int = 5999) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def start_background(host: str = "127.0.0.1", port: int = 5999) -> ThreadingHTTPServer:
    server = create_server(host, port)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5999)
    args = ap.parse_args()
    srv = create_server(args.host, args.port)
    print(f"Mock LLM listening on http://{args.host}:{args.port}/v1")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
