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

# 导入时尽量从原文里认出患者姓名（认不出就空着）。
_NAME_HEADER_RE = re.compile(
    r"^(?:患者姓名|病人姓名|姓名)\s*[:：]\s*(?P<name>[\u4e00-\u9fffA-Za-z·]{2,20})\s*$"
)
_NAME_IN_SPEECH_RE = [
    re.compile(r"请问是(?P<name>[\u4e00-\u9fff]{2,4})本人"),
    re.compile(r"是不是(?P<name>[\u4e00-\u9fff]{2,4})(?:本人|吗|呢)?"),
    re.compile(r"找一下(?P<name>[\u4e00-\u9fff]{2,4})"),
    re.compile(r"(?P<name>[\u4e00-\u9fff]{2,4})(?:先生|女士)(?:吗|么|呢)?"),
]
_BAD_NAME_WORDS = {
    "您好", "你好", "方便", "本人", "家属", "患者", "病人", "医院", "医生",
    "护士", "随访", "回访", "出院", "入院", "今天", "明天", "可以", "不行",
}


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


def _clean_person_name(value: str) -> str:
    name = re.sub(r"\s+", "", str(value or "").strip(" ，,。.!！？?、"))
    if not name or name in _BAD_NAME_WORDS:
        return ""
    if re.fullmatch(r"[\u4e00-\u9fffA-Za-z·]{2,20}", name):
        return name
    return ""


def extract_patient_name(raw: str, turns: list[dict] | None = None, meta: dict | None = None) -> str:
    """尽量从导入原文、元数据或对话里认出姓名；认不出返回空字符串。"""
    meta = meta or {}
    for key in ("patient_name", "name", "姓名", "患者姓名"):
        found = _clean_person_name(meta.get(key) or "")
        if found:
            return found

    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n")
    if text.strip().startswith("{") or text.strip().startswith("["):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            for key in ("patient_name", "name", "姓名", "患者姓名", "patientName"):
                found = _clean_person_name(data.get(key) or "")
                if found:
                    return found
            patient = data.get("patient")
            if isinstance(patient, dict):
                for key in ("name", "姓名", "patient_name"):
                    found = _clean_person_name(patient.get(key) or "")
                    if found:
                        return found

    for line in text.split("\n"):
        match = _NAME_HEADER_RE.match(line.strip())
        if match:
            found = _clean_person_name(match.group("name"))
            if found:
                return found

    for turn in turns or []:
        if turn.get("role") != "ai":
            continue
        speech = turn.get("text") or ""
        for pattern in _NAME_IN_SPEECH_RE:
            match = pattern.search(speech)
            if not match:
                continue
            found = _clean_person_name(match.group("name"))
            if found:
                return found
    return ""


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
                    for key in ("patient_name", "name", "姓名", "患者姓名", "patientName"):
                        if data.get(key):
                            meta[key] = data.get(key)
                    patient_name = extract_patient_name(text, turns, meta)
                    return {"meta": meta, "turns": turns, "patient_name": patient_name}
        if isinstance(data, list):
            turns = _parse_messages(data)
            if turns:
                patient_name = extract_patient_name(text, turns, meta)
                return {"meta": meta, "turns": turns, "patient_name": patient_name}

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
    patient_name = extract_patient_name(text, turns, meta)
    return {"meta": meta, "turns": turns, "patient_name": patient_name}
