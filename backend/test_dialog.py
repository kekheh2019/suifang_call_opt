"""不联网，检查对话解析是否把例子收成 AI / 患者。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dialog import extract_patient_name, parse_transcript, turns_to_text
from llm import fill_script_variables, script_variable_flags

ROOT = Path(__file__).resolve().parents[1]


def test_chat_sample_strips_break_and_roles():
    raw = (ROOT / "chat_samples" / "交互翻译_1797328885931.txt").read_text(encoding="utf-8")
    parsed = parse_transcript(raw)
    assert parsed["meta"]["caller"] == "2001"
    assert parsed["turns"][0]["role"] == "ai"
    assert "<break" not in parsed["turns"][0]["text"]
    assert parsed["turns"][1]["role"] == "patient"
    assert parsed["turns"][1]["text"] == "嗯。"
    text = turns_to_text(parsed["turns"][:2])
    assert text.startswith("AI：喂？您好！")
    assert "患者：嗯。" in text


def test_plain_dialogue():
    raw = (
        "AI：您好，我是随访。\n"
        "患者：方便。\n"
        "AI：最近恢复怎么样？\n"
        "患者：还行。\n"
    )
    parsed = parse_transcript(raw)
    assert parsed["turns"][0]["role"] == "ai"
    assert parsed["turns"][1]["role"] == "patient"
    assert len(parsed["turns"]) == 4


def test_messages_json():
    raw = '{"messages":[{"role":"assistant","content":"您好"},{"role":"patient","content":"方便"}]}'
    parsed = parse_transcript(raw)
    assert [item["role"] for item in parsed["turns"]] == ["ai", "patient"]


def test_extract_patient_name_from_speech_and_header():
    raw = (
        "姓名：张三\n"
        "AI：请问是张三本人吗？\n"
        "患者：是我。\n"
    )
    parsed = parse_transcript(raw)
    assert parsed["patient_name"] == "张三"
    assert extract_patient_name(raw, parsed["turns"], parsed["meta"]) == "张三"


def test_script_variables_and_fill():
    flags = script_variable_flags("请问是{{name}}本人，说明：{{patient_info}}")
    assert flags["has_name"] and flags["has_patient_info"]
    assert not script_variable_flags("没有变量")["has_name"]
    filled = fill_script_variables(
        "请问是{{name}}本人，说明：{{patient_info}}",
        {"name": "李四", "patient_info": "骨科术后第7天"},
    )
    assert filled == "请问是李四本人，说明：骨科术后第7天"
    assert "您" in fill_script_variables("请问是{{name}}本人吗？", {})


if __name__ == "__main__":
    test_chat_sample_strips_break_and_roles()
    test_plain_dialogue()
    test_messages_json()
    test_extract_patient_name_from_speech_and_header()
    test_script_variables_and_fill()
    print("parser ok")
