"""Local settings storage (model credentials + sync preferences)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

SETTINGS_PATH: str = ""
_REAL_HOME_HINT = "此文件保存在本机 PaperWeave/data 目录，请勿提交到公开仓库。"

DEFAULTS = {
    "provider": "deepseek",
    "base_url": "https://api.deepseek.com/v1",
    "model": "deepseek-chat",
    "api_key": "",
    "temperature": 0.25,
    "concurrency": 3,
    "context_paragraphs": 1,
    "sync_delay_ms": 600,
    "auto_sync": True,
    "style_preset": "topconf",
    "custom_style": "",
    "request_timeout": 90,
}

STYLE_PRESETS = {
    "topconf": {
        "label": "顶会论文 · 自然克制",
        "desc": "清晰、具体、克制的顶会英文；中文自然准确，不堆砌套话。",
        "zh": (
            "中文目标风格：自然、准确、克制的学术中文，像领域内研究者用自己的语言重写，而不是机器直译。"
            "拆解生硬的翻译腔与过长的定语堆叠，避免「进行……的……」结构、公式化衔接（此外、值得注意的是、综上所述）"
            "和空泛四字排比；保留原句的信息、限定关系与论证力度。"
        ),
        "en": (
            "英文目标风格：自然、清晰、克制的顶会论文英文，像领域内母语学者亲手写的手稿，而不是 AI 生成的宣传文案。"
            "用具体动词与准确搭配，句长有自然变化，避免套话与空泛修饰（例如 delve, pivotal, underscore, showcase, "
            "meticulous, multifaceted, holistic, seamless, foster, leverage, realm, tapestry, testament, ever-evolving, "
            "cutting-edge, game-changer, it is worth noting, plays a crucial role 等），除非引用或固定术语必须使用。"
            "准确传达中文稿件的全部信息、逻辑关系、限定与语气，不新增中文里没有的贡献或过渡。"
        ),
    },
    "concise": {
        "label": "简洁紧凑 · 信息密度高",
        "desc": "在信息不丢失的前提下压缩冗余，适合篇幅紧张的投稿。",
        "zh": (
            "中文目标风格：简洁、紧凑、信息密度高的学术中文。删去冗余修饰、重复表述与不必要的元话语，"
            "让每句话都承担明确信息；不删减实质内容、限定、引用与数字，不生硬压缩成电报体。"
        ),
        "en": (
            "英文目标风格：简洁、紧凑、信息密度高的学术英文。优先使用主动、直接的动词，删去冗余修饰与空洞过渡，"
            "但完整保留全部信息、限定、数字与引用；不要省略冠词或写成电报体。避免 AI 套话与空泛修饰。"
        ),
    },
    "humanities": {
        "label": "人文社科 · 流畅可读",
        "desc": "更重视行文节奏、衔接与可读性，适合 HCI、社科与综述。",
        "zh": (
            "中文目标风格：流畅、有节奏、可读性强的学术中文，允许符合领域习惯的铺陈与过渡，但避免空泛抒情、"
            "套话与四字排比。保持论证的层次与语气，不把复杂论述过度简化。"
        ),
        "en": (
            "英文目标风格：流畅、有节奏、可读性强的学术英文，句长与句式自然变化，衔接清楚，语气克制而准确；"
            "避免 AI 宣传腔与空泛修饰，不新增原文没有的论断，也不把复杂论证过度简化。"
        ),
    },
    "faithful": {
        "label": "忠实直译 · 少改写",
        "desc": "尽量保持原句结构与措辞，只做必要的通顺处理，适合核对原意。",
        "zh": (
            "中文目标风格：忠实、通顺的直译。尽量保留原句的语序、信息组织与措辞，只做消除歧义和基本通顺所必需的调整；"
            "不主动润色、不改变修辞与语气，但仍需保证中文语法正确。"
        ),
        "en": (
            "英文目标风格：忠实、通顺的直译。尽量保留中文原句的语序、信息组织与措辞，只做符合英文语法所必需的调整；"
            "不主动润色、不增删信息，保持原有的语气与限定强度。"
        ),
    },
}


def init(data_dir: str) -> None:
    global SETTINGS_PATH
    SETTINGS_PATH = os.path.join(data_dir, "settings.json")


def _read_file() -> dict:
    if not SETTINGS_PATH or not os.path.exists(SETTINGS_PATH):
        return {}
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


OFFICIAL = {
    "deepseek": "https://api.deepseek.com/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "kimi": "https://api.moonshot.cn/v1",
    "zhipu": "https://open.bigmodel.cn/api/paas/v4",
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "siliconflow": "https://api.siliconflow.cn/v1",
    "opencode_go": "https://opencode.ai/inference/go/openai/v1",
}


def validate_endpoint(value):
    value = str(value or "").strip().rstrip("/")
    try:
        url = urlsplit(value)
        valid = (url.scheme in ("http", "https") and url.hostname and url.username is None
                 and not url.query and not url.fragment and chr(92) not in value
                 and not any(c.isspace() or ord(c) < 32 for c in value)
                 and url.port != 0 and len(value) <= 600)
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("请填写有效的模型地址，不能含账号、密码、查询参数或片段。")
    if url.scheme == "http" and url.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("远程模型服务请使用 HTTPS，本机服务可使用 HTTP。")
    return value


def _env_key(provider: str, *, generic=True) -> str:
    names = ["PAPERWEAVE_API_KEY"] if generic else []
    provider_env = {
        "openai": ["OPENAI_API_KEY"],
        "deepseek": ["DEEPSEEK_API_KEY"],
        "qwen": ["DASHSCOPE_API_KEY"],
        "kimi": ["MOONSHOT_API_KEY"],
        "zhipu": ["ZHIPUAI_API_KEY", "ZHIPU_API_KEY"],
        "openrouter": ["OPENROUTER_API_KEY"],
        "siliconflow": ["SILICONFLOW_API_KEY"],
        "opencode_go": ["OPENCODE_API_KEY", "OPENCODE_GO_API_KEY"],
    }
    names += provider_env.get(provider, [])
    for name in names:
        val = os.environ.get(name, "").strip()
        if val:
            return val
    return ""


def load_settings() -> dict:
    """Effective settings including the real API key (never send to clients)."""
    stored = _read_file()
    s = dict(DEFAULTS)
    for k in DEFAULTS:
        if k in stored and stored[k] is not None:
            s[k] = stored[k]

    # Environment fallbacks for endpoint/model (only if not explicitly stored).
    if not stored.get("base_url") and os.environ.get("PAPERWEAVE_BASE_URL"):
        s["base_url"] = os.environ["PAPERWEAVE_BASE_URL"].strip()
    if not stored.get("model") and os.environ.get("PAPERWEAVE_MODEL"):
        s["model"] = os.environ["PAPERWEAVE_MODEL"].strip()

    s["key_source"] = None
    try:
        s["base_url"] = validate_endpoint(s["base_url"])
    except ValueError:
        # Do not echo userinfo or token-bearing URLs from legacy configurations.
        s["base_url"] = ""
        s["api_key"] = ""
    if s["base_url"] and stored.get("api_key"):
        s["key_source"] = "settings"
    elif s["base_url"]:
        provider = str(s.get("provider") or "deepseek")
        endpoint = os.environ.get("PAPERWEAVE_BASE_URL", "").strip().rstrip("/")
        if endpoint and s["base_url"] == endpoint:
            s["api_key"] = os.environ.get("PAPERWEAVE_API_KEY", "").strip()
        if not s["api_key"] and OFFICIAL.get(provider) == s["base_url"]:
            # A generic key with no explicit URL belongs only to the default endpoint.
            s["api_key"] = _env_key(provider, generic=not endpoint and provider == DEFAULTS["provider"])
        if s["api_key"]:
            s["key_source"] = "env"
    for k, v in DEFAULTS.items():
        s.setdefault(k, v)
    return s


def _is_local_base(base_url: str) -> bool:
    try:
        return urlsplit(validate_endpoint(base_url)).hostname in ("localhost", "127.0.0.1", "::1")
    except ValueError:
        return False


def is_configured(s: dict) -> bool:
    if not (s.get("base_url") or "").strip() or not (s.get("model") or "").strip():
        return False
    if s.get("api_key"):
        return True
    return _is_local_base(s.get("base_url", ""))


def public_settings(s: dict | None = None) -> dict:
    if s is None:
        s = load_settings()
    out = {k: s.get(k, DEFAULTS[k]) for k in DEFAULTS}
    key = s.get("api_key") or ""
    out.pop("api_key", None)
    out["has_api_key"] = bool(key)
    out["api_key_hint"] = ("••••" + key[-4:]) if len(key) >= 8 else ("••••" if key else "")
    out["key_source"] = s.get("key_source")
    out["configured"] = is_configured(s)
    out["styles"] = [{"key": k, "label": v["label"], "desc": v["desc"]} for k, v in STYLE_PRESETS.items()]
    return out


def save_settings(payload: dict) -> dict:
    """Validate, merge with stored values (not env key), and persist."""
    stored = _read_file()
    base = dict(DEFAULTS)
    for k in DEFAULTS:
        if k in stored and stored[k] is not None:
            base[k] = stored[k]

    def as_bool(v, default):
        if isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            return bool(v)
        if isinstance(v, str):
            return v.strip().lower() in ("1", "true", "yes", "on")
        return default

    def clamp_num(v, lo, hi, default, integer=False):
        try:
            num = float(v)
        except (TypeError, ValueError):
            return default
        num = max(lo, min(hi, num))
        return int(round(num)) if integer else round(num, 2)

    if "provider" in payload:
        base["provider"] = str(payload["provider"] or "").strip()[:40] or DEFAULTS["provider"]
    if "base_url" in payload:
        endpoint = validate_endpoint(payload["base_url"])
        if (endpoint != str(base["base_url"]).rstrip("/") and base["api_key"]
                and not payload.get("clear_api_key") and not str(payload.get("api_key") or "").strip()):
            raise ValueError("模型地址已变更。请为新地址填写密钥，或先清除原密钥。")
        base["base_url"] = endpoint
    if "model" in payload:
        base["model"] = str(payload["model"] or "").strip()[:160]
    if "temperature" in payload:
        base["temperature"] = clamp_num(payload["temperature"], 0, 1.2, base.get("temperature", 0.25))
    if "concurrency" in payload:
        base["concurrency"] = clamp_num(payload["concurrency"], 1, 6, base.get("concurrency", 3), integer=True)
    if "context_paragraphs" in payload:
        base["context_paragraphs"] = clamp_num(payload["context_paragraphs"], 0, 2, base.get("context_paragraphs", 1), integer=True)
    if "sync_delay_ms" in payload:
        base["sync_delay_ms"] = clamp_num(payload["sync_delay_ms"], 250, 3000, base.get("sync_delay_ms", 600), integer=True)
    if "request_timeout" in payload:
        base["request_timeout"] = clamp_num(payload["request_timeout"], 20, 240, base.get("request_timeout", 90), integer=True)
    if "auto_sync" in payload:
        base["auto_sync"] = as_bool(payload["auto_sync"], bool(base.get("auto_sync", True)))
    if "style_preset" in payload:
        sp = str(payload["style_preset"] or "topconf")
        base["style_preset"] = sp if sp in STYLE_PRESETS else "topconf"
    if "custom_style" in payload:
        base["custom_style"] = str(payload["custom_style"] or "").strip()[:2500]

    # API key: omitted -> keep stored; clear_api_key -> remove; non-empty -> replace.
    if payload.get("clear_api_key"):
        base["api_key"] = ""
    elif isinstance(payload.get("api_key"), str) and payload["api_key"].strip():
        base["api_key"] = payload["api_key"].strip()[:500]

    if not SETTINGS_PATH:
        raise RuntimeError("settings module not initialized")
    Path(SETTINGS_PATH).parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_PATH + ".tmp"
    fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(base, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, SETTINGS_PATH)
    try:
        os.chmod(SETTINGS_PATH, 0o600)
    except OSError:
        pass
    return public_settings(load_settings())


def test_payload(payload: dict) -> dict:
    """Build effective settings from an unsaved test form (falls back to stored key)."""
    s = load_settings()
    if payload.get("base_url"):
        endpoint = validate_endpoint(payload["base_url"])
        if endpoint != s["base_url"]:
            s["api_key"] = ""
            s["key_source"] = None
        s["base_url"] = endpoint
    if payload.get("model"):
        s["model"] = str(payload["model"]).strip()
    if str(payload.get("api_key") or "").strip():
        s["api_key"] = str(payload["api_key"]).strip()
        s["key_source"] = "form"
    if payload.get("provider"):
        s["provider"] = str(payload["provider"]).strip()
    if payload.get("request_timeout"):
        s["request_timeout"] = max(10, min(240, int(float(payload["request_timeout"]))))
    return s
