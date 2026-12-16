"""把通话原文解析成一轮一轮的对话，并拼成历史对话文本。"""

from __future__ import annotations

import json
import re

# 语音停顿标记，不出现在给人看、用来打标的正文里。
_BREAK_RE = re.compile(r"<break\s+[^>]*/>", re.IGNORECASE)
# chat_samples 那种原始行：[时间] AI(号码): 话
_RAW_RE = re.compile(
    r"^\[(?P<time>[^\]]+)\]\s*(?P<who>AI|被叫)\s*\([^)]*\)\s*[:：]\s*(?P<text>.*)$"
)
# 已经是对话形式的一行。
_LINE_RE = re.compile(
    r"^(?P<who>AI|助手|随访员|护士|患者|病人|用户|家属|被叫)\s*[:：]\s*(?P<text>.*)$"
)

_AI_WHO = {"AI", "助手", "随访员", "护士", "assistant"}
_PATIENT_WHO = {"被叫", "患者", "病人", "用户", "家属", "patient", "user"}


def clean_speech(text: str) -> str:
    """去掉停顿标记和首尾空白。"""
    return _BREAK_RE.sub("", text or "").strip()


def _role(who: str) -> str:
    if who in _AI_WHO:
        return "ai"
    if who in _PATIENT_WHO:
        return "patient"
    raise ValueError(f"认不出说话人：{who}")


def turns_to_text(turns: list[dict]) -> str:
    """历史对话就是一行一轮：AI：…… / 患者：……"""
    lines = []
    for turn in turns:
        who = "AI" if turn.get("role") == "ai" else "患者"
        lines.append(f"{who}：{turn.get('text', '')}")
    return "\n".join(lines)


def _append(turns: list[dict], role: str, text: str) -> None:
    text = clean_speech(text)
    if not text:
        return
    turns.append({"role": role, "text": text})


def _parse_messages(messages: list) -> list[dict]:
    """原始 messages 里 assistant 对应 AI，patient / user 对应患者。"""
    turns = []
    for item in messages:
        if not isinstance(item, dict):
            continue
        role_name = str(item.get("role", "")).strip()
        content = item.get("content", "")
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )
        content = str(content)
        # 如果这一轮内容本身又是模型 JSON，只取出要对患者说的 text。
        stripped = content.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                obj = json.loads(stripped)
                if isinstance(obj, dict) and "text" in obj:
                    content = str(obj.get("text", ""))
            except json.JSONDecodeError:
                pass
        if role_name in _AI_WHO:
            _append(turns, "ai", content)
        elif role_name in _PATIENT_WHO:
            _append(turns, "patient", content)
    return turns


def parse_transcript(raw: str) -> dict:
    """解析一通电话。认不出对话时抛出 ValueError，提示给页面看。"""
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise ValueError("对话是空的")

    meta = {"call_id": "", "started_at": "", "caller": "", "callee": ""}
    # 整段是 JSON 时，按 messages 解析。
    if text.startswith("{") or text.startswith("["):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            messages = data.get("messages")
            if isinstance(messages, list):
                turns = _parse_messages(messages)
                if turns:
                    meta["call_id"] = str(data.get("call_id") or data.get("Call-ID") or "")
                    return {"meta": meta, "turns": turns}
        if isinstance(data, list):
            turns = _parse_messages(data)
            if turns:
                return {"meta": meta, "turns": turns}

    turns: list[dict] = []
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("Call-ID"):
            meta["call_id"] = stripped.split(":", 1)[-1].strip()
            continue
        if stripped.startswith("开始"):
            meta["started_at"] = stripped.split(":", 1)[-1].strip()
            continue
        if stripped.startswith("主叫"):
            meta["caller"] = stripped.split(":", 1)[-1].strip()
            continue
        if stripped.startswith("被叫") and ":" not in stripped[2:6] and "：" not in stripped[2:6]:
            # 「被叫    : 号码」是通话信息；「被叫：你好」是对话。
            if re.match(r"^被叫\s*[:：]\s*\d", stripped) or re.match(r"^被叫\s+[:：]", stripped):
                meta["callee"] = stripped.split(":", 1)[-1].split("：", 1)[-1].strip()
                continue
        raw_match = _RAW_RE.match(stripped)
        if raw_match:
            _append(turns, _role(raw_match.group("who")), raw_match.group("text"))
            continue
        line_match = _LINE_RE.match(stripped)
        if line_match:
            _append(turns, _role(line_match.group("who")), line_match.group("text"))
            continue
        if turns:
            turns[-1]["text"] = clean_speech(turns[-1]["text"] + line)

    if not turns:
        raise ValueError("没有认出对话。请使用 AI：/患者：，或 chat_samples 那种 [时间] AI(号码): 的格式。")
    return {"meta": meta, "turns": turns}
