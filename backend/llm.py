"""调用 OpenAI 兼容接口，并把模型输出收成 text / finished。"""

from __future__ import annotations

import json
import logging
import re
import time

import httpx

logger = logging.getLogger("ai_call_opt")


class ModelError(Exception):
    """给页面看的白话错误。"""


def _cached_tokens(usage: dict):
    details = usage.get("prompt_tokens_details")
    if not isinstance(details, dict):
        return None
    return _as_int(details.get("cached_tokens"))


def _as_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def fill_system_prompt(system_prompt: str, max_reply_chars: int) -> str:
    """只替换 {max_reply_chars}，不动正文里的其它花括号。"""
    return (system_prompt or "").replace("{max_reply_chars}", str(max_reply_chars))


_VAR_RE = re.compile(r"\{\{(\w+)\}\}")


def script_variable_flags(instruction: str) -> dict:
    """话术指令里出现了哪些患者变量，用来决定页面要不要显示对应输入框。"""
    keys = set(_VAR_RE.findall(instruction or ""))
    return {
        "has_name": "name" in keys,
        "has_patient_info": "patient_info" in keys,
    }


def fill_script_variables(instruction: str, variables: dict | None = None) -> str:
    """把话术里的 {{name}}、{{patient_info}} 等变量换成患者信息；姓名空着时用「您」。"""
    text = instruction or ""
    mapping = {str(key): str(value or "").strip() for key, value in (variables or {}).items()}
    for key, value in mapping.items():
        replacement = value if value else ("您" if key == "name" else "")
        text = text.replace("{{" + key + "}}", replacement)

    def leftover(match: re.Match) -> str:
        key = match.group(1)
        if key == "name":
            return "您"
        return ""

    return _VAR_RE.sub(leftover, text)


def build_patient_background(
    patient_name: str = "",
    patient_info: str = "",
    background: str = "",
) -> str:
    """拼成一段给模型看的患者信息。"""
    parts = []
    name = (patient_name or "").strip()
    info = (patient_info or "").strip()
    extra = (background or "").strip()
    if name:
        parts.append(f"姓名：{name}")
    if info:
        parts.append(info)
    if extra and extra not in parts:
        parts.append(extra)
    return "；".join(parts)


def build_user_payload(instruction: str, history_text: str, background: str = "") -> str:
    history = history_text or ""
    if background:
        history = f"【患者信息】{background}\n{history}".strip()
    payload = {"话术指令": instruction, "历史对话": history}
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _friendly_http_error(status: int, body: str) -> str:
    if status in (401, 403):
        return "密钥不对，或这把钥匙没有权限。"
    if status == 404:
        return "地址或模型名字不对，接口没有找到。"
    if status == 429:
        return "请求太频繁了，等一会儿再试。"
    short = body.strip().replace("\n", " ")[:180]
    return f"模型接口返回了错误（{status}）。{short}"


async def chat(settings: dict, system_prompt: str, user_content: str, temperature: float = 0.1) -> dict:
    key = (settings.get("api_key") or "").strip()
    model = (settings.get("model") or "").strip()
    base = (settings.get("base_url") or "").strip().rstrip("/")
    if not key:
        raise ModelError("还没填密钥。请在项目里的 .env 填写 OPENAI_API_KEY，保存后再测。")
    if not model:
        raise ModelError("还没填模型名。请在项目里的 .env 填写 OPENAI_MODEL，保存后再测。")
    if not base:
        raise ModelError("还没填接口地址。请在项目里的 .env 填写 OPENAI_BASE_URL，保存后再测。")
    url = f"{base}/chat/completions"
    payload = {
        "model": model,
        "temperature": temperature,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }
    started = time.perf_counter()

    def record(status: str, usage: dict | None = None) -> None:
        elapsed = time.perf_counter() - started
        usage = usage or {}
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        cached_tokens = _cached_tokens(usage)
        logger.info(
            "LLM请求 model=%s 耗时=%.3f秒 status=%s prompt_tokens=%s completion_tokens=%s cached_tokens=%s",
            model,
            elapsed,
            status,
            prompt_tokens if prompt_tokens is not None else "-",
            completion_tokens if completion_tokens is not None else "-",
            cached_tokens if cached_tokens is not None else "-",
        )

    try:
        async with httpx.AsyncClient(timeout=90) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
            )
    except httpx.TimeoutException as exc:
        record("超时")
        logger.warning("模型超时: %s", exc)
        raise ModelError("等太久了，模型没有在规定时间内回答。") from exc
    except httpx.HTTPError as exc:
        record("网络错误")
        logger.warning("模型网络错误: %s", exc)
        raise ModelError("地址连不上。请检查接口地址和网络。") from exc
    if response.status_code >= 400:
        record(str(response.status_code))
        logger.warning("模型接口错误 %s %s", response.status_code, response.text[:500])
        raise ModelError(_friendly_http_error(response.status_code, response.text))
    try:
        data = response.json()
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        record(str(response.status_code))
        logger.warning("模型返回无法读取: %s", response.text[:500])
        raise ModelError("模型返回的内容无法读取。") from exc
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        )
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    record(str(response.status_code), usage)
    return {
        "content": str(content or ""),
        "prompt_tokens": _as_int(usage.get("prompt_tokens")),
        "completion_tokens": _as_int(usage.get("completion_tokens")),
        "cached_tokens": _cached_tokens(usage),
    }


def parse_json_object(text: str) -> dict:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?", "", raw).strip()
        raw = re.sub(r"```$", "", raw).strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("没有找到 JSON")
        data = json.loads(raw[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("JSON 不是一个对象")
    return data


def as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "是"}
    return bool(value)


def parse_reply(content: str) -> dict:
    """模型本轮应只输出 {"text","finished"}。失败时 ok 为 False。"""
    try:
        data = parse_json_object(content)
    except (ValueError, json.JSONDecodeError):
        return {"ok": False, "text": "", "finished": False, "raw": content, "error": "这一轮没有按规定格式回答"}
    if "text" not in data:
        return {"ok": False, "text": "", "finished": False, "raw": content, "error": "这一轮没有按规定格式回答"}
    return {
        "ok": True,
        "text": str(data.get("text", "")).strip(),
        "finished": as_bool(data.get("finished", False)),
        "raw": content,
        "error": "",
    }
