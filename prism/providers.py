"""Fixed destinations for optional vision backends. No proxy or environment discovery."""

from __future__ import annotations

import http.client
import json
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from . import vault


@dataclass(frozen=True)
class Service:
    title: str
    model: str
    host: str
    path: str


SERVICES = MappingProxyType(
    {
        "chatgpt": Service("我的 ChatGPT 套餐", "", "", ""),
        "deepseek": Service("DeepSeek", "deepseek-flash", "api.deepseek.com", "/chat/completions"),
        "openrouter": Service("OpenRouter", "", "openrouter.ai", "/api/v1/chat/completions"),
        "openai": Service("OpenAI", "", "api.openai.com", "/v1/chat/completions"),
        "anthropic": Service("Anthropic", "", "api.anthropic.com", "/v1/chat/completions"),
        "gemini": Service(
            "Gemini", "", "generativelanguage.googleapis.com", "/v1beta/openai/chat/completions"
        ),
        "ollama": Service("Ollama · 本机", "qwen2.5vl:7b", "127.0.0.1", "/v1/chat/completions"),
    }
)


def _service(provider):
    if not isinstance(provider, str) or provider not in SERVICES:
        raise ValueError("不支持的模型服务。")
    return SERVICES[provider]


def validate(provider, model=""):
    service = _service(provider)
    if not model and not service.model and provider != "chatgpt":
        raise ValueError("请填写该服务中可用的视觉模型名称。")
    if not isinstance(model, str) or (
        model
        and (
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,118}[a-zA-Z0-9]", model)
            or any(t in model.lower() for t in ("..", "//", "sk-", "aiza", "bearer"))
            or ("/" in model and provider != "openrouter")
        )
    ):
        raise ValueError("只填写模型名，不要填写地址或密钥。")
    if provider == "ollama" and re.search(r"cloud|remote|online|ollama\.com", model, re.IGNORECASE):
        raise ValueError("Ollama 仅允许已安装的本机模型。")


def name(provider):
    return _service(provider).title


def _file(folder, provider):
    _service(provider)
    if provider in ("ollama", "chatgpt"):
        raise ValueError("此服务不使用 API 密钥。")
    return Path(folder) / f"{provider}.dat"


def ready(folder, provider):
    _service(provider)
    if provider == "chatgpt":
        from . import plan

        return plan.executable() is not None
    return provider == "ollama" or _file(folder, provider).is_file()


def check_key(provider, value):
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{15,384}", value):
        raise ValueError("请检查密钥格式。")
    for prefix, source in (
        ("sk-or-", "openrouter"),
        ("sk-ant-", "anthropic"),
        ("sk-proj-", "openai"),
        ("AIza", "gemini"),
    ):
        if value.startswith(prefix) and source != provider:
            raise ValueError("该密钥似乎属于其他服务，请核对。")
    return value


def save(folder, provider, value):
    dest = _file(folder, provider)
    value = check_key(provider, value.strip() if isinstance(value, str) else "")
    if provider == "deepseek":
        vault.Vault(Path(folder)).save(value)
        return
    # Tag inside DPAPI protection, so swapping two .dat files cannot swap providers.
    sealed = vault.protect((provider + "\0" + value).encode("ascii"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as stream:
            temp = Path(stream.name)
            stream.write(sealed)
        temp.replace(dest)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def delete(folder, provider):
    _file(folder, provider).unlink(missing_ok=True)


def _secret(folder, provider):
    if provider == "deepseek":
        return check_key(provider, vault.Vault(folder).read())
    path = _file(folder, provider)
    try:
        if path.stat().st_size > 8192:
            raise ValueError()
        tag, sep, key = vault.unprotect(path.read_bytes()).decode("ascii").partition("\0")
        if not sep or tag != provider:
            raise ValueError()
        return check_key(provider, key)
    except (OSError, ValueError):
        raise ValueError("请在更多设置中重新保存所选服务的密钥。") from None


@dataclass(frozen=True)
class Session:
    """Bind one task to its selected service. Never cache a decrypted key."""

    folder: Path
    provider: str
    model: str

    def __call__(self):
        if not ready(self.folder, self.provider):
            raise ValueError("请先保存该服务的密钥。")
        return self


def session(folder, provider="deepseek", model=""):
    validate(provider, model)
    return Session(Path(folder), provider, model or SERVICES[provider].model)


def _post(client, path, payload, secret="", limit=262144):
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = "Bearer " + secret
    client.request(
        "POST", path, body=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=headers
    )
    response = client.getresponse()
    if response.status != 200:
        # No Location processing, retries, or error body in the UI.
        raise ValueError()
    body = response.read(limit + 1)
    if len(body) > limit or (secret and secret.encode("ascii") in body):
        raise ValueError()
    result = json.loads(body)
    if not isinstance(result, dict):
        raise ValueError()
    if secret and secret in json.dumps(result, ensure_ascii=False):
        raise ValueError()
    return result


def _local_only(client, model):
    # Loopback also serves cloud-backed aliases. Check the installed model
    # before sending the task or its frame, not merely the requested tag.
    found = _post(client, "/api/show", {"model": model}, limit=4_194_304)
    if (
        found.get("remote_host")
        or found.get("remote_model")
        or not isinstance(found.get("model_info"), dict)
        or not found["model_info"]
        or not isinstance(found.get("capabilities"), list)
        or "vision" not in found.get("capabilities", [])
        or not isinstance(found.get("details"), dict)
        or found["details"].get("format") != "gguf"
    ):
        raise ValueError()


def complete(selected: Session, data: dict):
    """Return the same chat-completion envelope as the default DeepSeek client."""
    validate(selected.provider, selected.model)
    provider = selected.provider
    if provider == "chatgpt":
        from . import plan

        return plan.complete(selected.model, data)
    service = SERVICES[provider]
    local = provider == "ollama"
    secret = "" if local else _secret(selected.folder, provider)
    payload = {"model": selected.model, "messages": data["messages"]}
    if provider == "openai":
        payload.update(max_completion_tokens=1200, store=False)
    else:
        payload["max_tokens"] = data.get("max_tokens", 480)
    if provider == "deepseek":
        payload["thinking"] = {"type": "disabled"}
    client = (
        http.client.HTTPConnection("127.0.0.1", 11434, timeout=55)
        if local
        else http.client.HTTPSConnection(service.host, timeout=22)
    )
    try:
        if local:
            _local_only(client, selected.model)
        return _post(client, service.path, payload, secret)
    except (OSError, ValueError, TypeError, http.client.HTTPException, RecursionError):
        if local:
            raise ValueError("请启动本机 Ollama，并确认已安装支持看图的本地 GGUF 模型。") from None
        raise ValueError(service.title + " 请求失败，请检查密钥、模型权限和网络。") from None
    finally:
        client.close()
