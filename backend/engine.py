"""测试一条样例，并按未通过的结果循环修改话术 prompt。"""

from __future__ import annotations

import difflib
import json
import logging
import re

import storage
from llm import (
    ModelError,
    as_bool,
    build_patient_background,
    build_user_payload,
    chat,
    fill_script_variables,
    fill_system_prompt,
    parse_json_object,
    parse_reply,
)

logger = logging.getLogger("ai_call_opt")


def line_changes(old: str, new: str) -> list[dict]:
    """把两段话术收成「加上了 / 删掉了 / 改成了」，方便页面对照。"""
    old_lines = (old or "").splitlines()
    new_lines = (new or "").splitlines()
    changes = []
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "delete":
            for line in old_lines[i1:i2]:
                changes.append({"op": "delete", "old": line, "new": ""})
        elif tag == "insert":
            for line in new_lines[j1:j2]:
                changes.append({"op": "insert", "old": "", "new": line})
        else:
            removed = old_lines[i1:i2]
            added = new_lines[j1:j2]
            count = max(len(removed), len(added))
            for index in range(count):
                changes.append({
                    "op": "replace",
                    "old": removed[index] if index < len(removed) else "",
                    "new": added[index] if index < len(added) else "",
                })
    return changes


def _local_fail(reply: dict, sample: dict, max_chars: int) -> str:
    if not reply.get("ok"):
        return reply.get("error") or "这一轮没有按规定格式回答"
    if reply.get("finished") != bool(sample.get("expected_finished")):
        expect = "结束" if sample.get("expected_finished") else "还没结束"
        actual = "结束" if reply.get("finished") else "还没结束"
        return f"finished 不一致：标记是{expect}，模型说的是{actual}。"
    if len(reply.get("text") or "") > max_chars:
        return f"超过字数上限，这一句有 {len(reply.get('text') or '')} 字，上限是 {max_chars}。"
    return ""


async def judge(settings: dict, sample: dict, reply: dict) -> dict:
    """意思是否贴近、规则有没有再犯，交给模型判断。格式和 finished 先在本地看。"""
    max_chars = int(settings.get("max_reply_chars") or 100)
    local = _local_fail(reply, sample, max_chars)
    if local:
        return {"passed": False, "reason": local}
    expected = (sample.get("expected_text") or "").strip()
    rules = sample.get("rules") or []
    note = (sample.get("note") or "").strip()
    comment = (sample.get("call_comment") or "").strip()
    if not expected and not rules and not note and not comment:
        return {"passed": True, "reason": "格式、结束标记和字数都符合。这条没有写正确说法或规则。"}
    system = (
        "你是随访话术的阅卷老师。只输出 JSON："
        '{"passed": true或false, "reason": "一句话原因"}。'
        "只看整体意思是否贴近正确说法：问的事情对不对、态度对不对、有没有说反。"
        "不要抠某一个字、某一句敬称或个别用词；措辞略有不同但意思对，就算通过。"
        "只有明显漏问关键内容、说反、或备注里写明必须避免的问题再次出现时，才判未通过。"
        "没有给出的项目就不要拿来判错。"
    )
    user = (
        f"历史对话：\n{sample.get('history_text') or '（没有更早的对话）'}\n\n"
        f"模型这一句：{reply.get('text')}\n"
        f"正确说法：{expected or '（没有写）'}\n"
        f"规则：{'、'.join(rules) if rules else '（没有）'}\n"
        f"补充说明：{note or '（没有）'}\n"
        f"整通评语：{comment or '（没有）'}"
    )
    try:
        content = (await chat(settings, system, user, temperature=0))["content"]
        data = parse_json_object(content)
    except (ModelError, ValueError, Exception) as exc:
        logger.warning("阅卷失败: %s", exc)
        if isinstance(exc, ModelError):
            raise
        return {"passed": False, "reason": "阅卷没有返回清楚的结果，先记为未通过。"}
    return {"passed": bool(data.get("passed")), "reason": str(data.get("reason") or "").strip() or "已阅卷"}


def verdicts_from_judge_json(data: dict, ids: list[int]) -> dict[int, dict]:
    """把一次评价返回的 JSON 拆成每条的对错。少了任何一条就视为这次评价没写全。"""
    items = data.get("items")
    if not isinstance(items, list):
        raise ValueError("评价结果里没有条目")
    wanted = set(ids)
    found: dict[int, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            number = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if number not in wanted or number in found:
            continue
        reason = str(item.get("reason") or "").strip() or "已评价"
        found[number] = {"passed": as_bool(item.get("passed")), "reason": reason}
    missing = [number for number in ids if number not in found]
    if missing:
        raise ValueError("评价结果少了条目")
    return found


async def judge_batch(settings: dict, items: list[dict]) -> dict[int, dict]:
    """一次评价多条。每条仍单独给出通过或未通过。"""
    if not items:
        return {}
    system = (
        "你是随访话术的阅卷老师。一次评多条，每条单独给结论，不要互相影响。"
        "只输出 JSON："
        '{"items":[{"id":题目里的数字,"passed":true或false,"reason":"一句话原因"}]}。'
        "只看整体意思是否贴近正确回复：该问的事有没有问到、有没有说反。"
        "不要抠某一个字、敬称或个别措辞；说法不同但意思对，就算通过。"
        "备注里写明的硬性要求要满足；没有备注就不要额外挑错。"
        "每条都要返回，id 必须和题目里的一样。"
    )
    blocks = []
    for item in items:
        blocks.append(
            f"【第 {item['id']} 条】\n"
            f"对话：\n{item.get('dialogue') or '（没有更早的对话）'}\n"
            f"模型这一句：{item.get('reply') or ''}\n"
            f"正确回复：{item.get('expected') or ''}\n"
            f"备注：{item.get('note') or '（没有）'}"
        )
    content = (await chat(settings, system, "\n\n".join(blocks), temperature=0))["content"]
    data = parse_json_object(content)
    return verdicts_from_judge_json(data, [int(item["id"]) for item in items])


async def run_reply(settings: dict, script: dict, instruction: str, sample: dict) -> dict:
    system = fill_system_prompt(script.get("system_prompt", ""), int(settings.get("max_reply_chars") or 100))
    variables = dict(sample.get("variables") or {})
    patient_name = (sample.get("patient_name") or variables.get("name") or "").strip()
    patient_info = (sample.get("patient_info") or variables.get("patient_info") or "").strip()
    if patient_name:
        variables["name"] = patient_name
    if patient_info:
        variables["patient_info"] = patient_info
    filled = fill_script_variables(instruction, variables)
    background = build_patient_background(
        patient_name=patient_name,
        patient_info=patient_info,
        background=sample.get("background") or "",
    )
    user = build_user_payload(filled, sample.get("history_text") or "", background)
    result = await chat(settings, system, user, temperature=0.4)
    reply = parse_reply(result["content"])
    reply["prompt_tokens"] = result.get("prompt_tokens")
    reply["completion_tokens"] = result.get("completion_tokens")
    reply["cached_tokens"] = result.get("cached_tokens")
    return reply


async def test_sample(settings: dict, script: dict, instruction: str, sample: dict) -> dict:
    reply = await run_reply(settings, script, instruction, sample)
    verdict = await judge(settings, sample, reply)
    result = {
        "name": sample.get("name"),
        "reply_text": reply.get("text", ""),
        "reply_finished": reply.get("finished", False),
        "passed": verdict["passed"],
        "reason": verdict["reason"],
        "format_ok": reply.get("ok", False),
        "script_prompt": instruction,
    }
    updated = dict(sample)
    updated["last_result"] = {
        **result,
        "tested_at": storage.now_text(),
    }
    storage.save_sample(
        script["name"],
        sample["_collection"],
        updated,
        "测试通过" if verdict["passed"] else "未测试通过",
    )
    return result


def _parse_rewrite_payload(content: str) -> dict:
    """解析改写结果。优先 JSON；失败时再按分隔标记捞。"""
    try:
        data = parse_json_object(content)
        new_script = str(data.get("new_script") or "").strip()
        if new_script:
            notes = data.get("notes") or []
            if not isinstance(notes, list):
                notes = [str(notes)]
            return {
                "new_script": new_script,
                "direction": str(data.get("direction") or "").strip(),
                "notes": [str(item) for item in notes],
            }
    except (ValueError, json.JSONDecodeError, TypeError):
        pass

    script_match = re.search(
        r"<<<SCRIPT>>>\s*([\s\S]*?)\s*<<<END_SCRIPT>>>",
        content or "",
    )
    if script_match:
        direction_match = re.search(
            r"<<<DIRECTION>>>\s*([\s\S]*?)\s*<<<END_DIRECTION>>>",
            content or "",
        )
        notes_match = re.search(
            r"<<<NOTES>>>\s*([\s\S]*?)\s*<<<END_NOTES>>>",
            content or "",
        )
        notes_raw = (notes_match.group(1) if notes_match else "").strip()
        notes = [line.strip("- ").strip() for line in notes_raw.splitlines() if line.strip()]
        return {
            "new_script": script_match.group(1).strip(),
            "direction": (direction_match.group(1).strip() if direction_match else ""),
            "notes": notes,
        }
    raise ModelError("改写结果读不出来，模型没有按约定格式返回。")


async def rewrite_prompt(
    settings: dict,
    current_prompt: str,
    failures: list[dict],
    passes: list[dict],
    guidance: str = "",
) -> dict:
    system = (
        "你在修改电话随访的「话术 prompt」。这是给助手看的流程说明，不是直接对患者说的话。"
        "改动要粗、要少：只改真正导致失败的流程/分支/关键约束，不要逐句润色，不要为敬称、个别用词做细碎修改。"
        "尽量保留原来的结构和写法，避免大段重写。不要把已经通过的题改坏。"
        "不要改输出格式要求，那些在系统 prompt 里，不归你改。"
        "优先输出 JSON："
        '{"direction":"一两句话优化方向","notes":["改了什么，每条一句"],"new_script":"完整新话术"}。'
        "如果 new_script 里有很多引号、换行，导致 JSON 容易写坏，就改用下面标记格式，不要混用："
        "<<<DIRECTION>>>方向<<<END_DIRECTION>>>"
        "<<<NOTES>>>每行一条说明<<<END_NOTES>>>"
        "<<<SCRIPT>>>完整新话术<<<END_SCRIPT>>>"
    )
    fail_text = []
    for item in failures:
        fail_text.append(
            f"- 样例 {item['name']}：模型说「{item.get('reply_text', '')}」，"
            f"finished={item.get('reply_finished')}。原因：{item.get('reason', '')}。"
            f"正确说法：{item.get('expected_text') or '（没写）'}。"
            f"规则：{'、'.join(item.get('rules') or []) or '（没写）'}。"
            f"备注：{item.get('note') or '（没写）'}。"
        )
    pass_text = [f"- {item['name']} 已通过，别改坏。" for item in passes[:8]]
    guide = (guidance or "").strip()
    user = (
        f"当前话术 prompt：\n{current_prompt}\n\n"
        + (f"可参考的沉淀优化方向（供指导，不要机械照抄成细碎修改）：\n{guide}\n\n" if guide else "")
        + f"没通过的：\n" + "\n".join(fail_text) + "\n\n"
        + f"已经通过的：\n" + ("\n".join(pass_text) if pass_text else "（这一轮没有）")
    )
    content = (await chat(settings, system, user, temperature=0.2))["content"]
    try:
        parsed = _parse_rewrite_payload(content)
    except ModelError:
        # 再要一次，明确改用标记格式，避免 JSON 转义写坏。
        repair = (
            "上一次输出无法解析。请只按标记格式重写，不要输出 JSON，不要输出其它解释：\n"
            "<<<DIRECTION>>>一两句话<<<END_DIRECTION>>>\n"
            "<<<NOTES>>>每行一条<<<END_NOTES>>>\n"
            "<<<SCRIPT>>>完整新话术<<<END_SCRIPT>>>"
        )
        content = (await chat(settings, system, repair + "\n\n" + user, temperature=0.1))["content"]
        parsed = _parse_rewrite_payload(content)
    if not parsed.get("new_script"):
        raise ModelError("模型没有给出新的话术 prompt。")
    return parsed


async def merge_sediment_guidance(
    settings: dict,
    script_items: list[str],
    global_items: list[str],
) -> str:
    """把本话术沉淀和全部话术沉淀合并成 1、2、3、4 条目，给新建优化时参考。"""
    script_lines = [str(item).strip() for item in (script_items or []) if str(item).strip()]
    global_lines = [str(item).strip() for item in (global_items or []) if str(item).strip()]
    if not script_lines and not global_lines:
        return ""
    raw_block = (
        "本话术沉淀：\n"
        + ("\n".join(f"- {item}" for item in script_lines) if script_lines else "（没有）")
        + "\n\n全部话术沉淀：\n"
        + ("\n".join(f"- {item}" for item in global_lines) if global_lines else "（没有）")
    )
    system = (
        "你在合并电话随访话术的「优化方向沉淀」。"
        "把两边内容去重、合并相近说法，整理成粗粒度的优化方向，不要抠个别用词。"
        "只输出 JSON：{\"items\":[\"方向1\",\"方向2\"]}。"
        "条目控制在 3 到 8 条；没有内容就输出空数组。"
    )
    try:
        content = (await chat(settings, system, raw_block, temperature=0.2))["content"]
        data = parse_json_object(content)
        items = data.get("items") if isinstance(data, dict) else None
        cleaned: list[str] = []
        if isinstance(items, list):
            for item in items:
                text = str(item or "").strip()
                if text and text not in cleaned:
                    cleaned.append(text)
        if cleaned:
            return "\n".join(f"{index}. {text}" for index, text in enumerate(cleaned, start=1))
    except Exception as exc:
        logger.warning("合并沉淀方向失败: %s", exc)
    fallback = []
    for text in script_lines + global_lines:
        if text not in fallback:
            fallback.append(text)
    return "\n".join(f"{index}. {text}" for index, text in enumerate(fallback, start=1))


def _change_summary_lines(changes: list[dict], limit: int = 30) -> list[str]:
    lines = []
    for item in (changes or [])[:limit]:
        op = item.get("op")
        if op == "delete":
            lines.append(f"删掉：{item.get('old') or ''}")
        elif op == "insert":
            lines.append(f"加上：{item.get('new') or ''}")
        else:
            lines.append(f"把「{item.get('old') or ''}」改成「{item.get('new') or ''}」")
    return lines


async def summarize_directions(
    settings: dict,
    original_prompt: str,
    final_prompt: str,
    changes: list[dict],
    notes: list[str],
    failure_summary: list[str],
    opt_count: int,
) -> list[str]:
    """优化结束后，由模型归纳通用修改方向；没有可沉淀结论时返回空列表。"""
    if original_prompt.strip() == final_prompt.strip() and int(opt_count or 0) <= 0:
        return []
    change_lines = _change_summary_lines(changes)
    useful_notes = []
    for raw in notes or []:
        text = str(raw or "").strip()
        if not text:
            continue
        if text.startswith("基线正确率"):
            continue
        if text.startswith("改写失败"):
            continue
        if text.startswith("决策") or "决策:" in text or "决策：" in text:
            continue
        if "正确率" in text and ("/" in text) and len(text) < 40:
            continue
        useful_notes.append(text)
    system = (
        "你在总结这次电话随访话术优化的「修改方向」。"
        "根据多轮测试与改写的结果，归纳以后还能复用的通用结论。"
        "要求："
        "1. 只写通用性的话术写法/流程约束，不要点名某一条样例、某一句患者原话、某一个具体对话；"
        "2. 不要写执行日志，例如「决策: test」「正确率 0/3」「第几步先测再改」；"
        "3. 不要抠某一个字或敬称；写粗一点的规则；"
        "4. 没有值得沉淀的结论就输出空数组。"
        "只输出 JSON：{\"items\":[\"方向1\",\"方向2\"]}。"
        "条目控制在 0 到 6 条。"
    )
    user = (
        f"改写次数：{int(opt_count or 0)}\n"
        f"话术是否有变化：{'有' if original_prompt.strip() != final_prompt.strip() else '无'}\n\n"
        f"改动摘要：\n" + ("\n".join(change_lines) if change_lines else "（没有行级差异）") + "\n\n"
        f"改写说明：\n"
        + ("\n".join(f"- {item}" for item in useful_notes[:16]) if useful_notes else "（没有）")
        + "\n\n"
        f"失败原因摘录（只当线索，不要复述具体对话）：\n"
        + ("\n".join(f"- {item}" for item in (failure_summary or [])[:16]) if failure_summary else "（没有）")
    )
    try:
        content = (await chat(settings, system, user, temperature=0.2))["content"]
        data = parse_json_object(content)
        items = data.get("items") if isinstance(data, dict) else None
        cleaned: list[str] = []
        if isinstance(items, list):
            for item in items:
                text = str(item or "").strip()
                if not text:
                    continue
                if text.startswith("决策") or "决策:" in text or "决策：" in text:
                    continue
                if text not in cleaned:
                    cleaned.append(text)
        return cleaned
    except Exception as exc:
        logger.warning("生成修改方向失败: %s", exc)
        return []


async def summarize_experience(
    settings: dict,
    original_prompt: str,
    final_prompt: str,
    changes: list[dict],
    notes: list[str],
    failure_summary: list[str],
) -> str:
    """根据改前后差异和失败原因，写一段这次优化经验。"""
    if original_prompt.strip() == final_prompt.strip():
        return "这次话术没有改动。"
    change_lines = _change_summary_lines(changes)
    system = (
        "你在总结电话随访话术的一次优化经验。用白话写 3 到 6 句。"
        "只输出 JSON：{\"experience\":\"经验全文\"}。"
        "写清改了什么、为了解决什么失败、以后同类问题可以怎么写话术。不要复述整段话术原文。"
    )
    user = (
        f"改动摘要：\n" + ("\n".join(change_lines) if change_lines else "（没有行级差异）") + "\n\n"
        f"改写说明：\n" + ("\n".join(f"- {item}" for item in notes[:12]) if notes else "（没有）") + "\n\n"
        f"失败原因摘录：\n"
        + ("\n".join(f"- {item}" for item in failure_summary[:12]) if failure_summary else "（没有）")
    )
    try:
        content = (await chat(settings, system, user, temperature=0.2))["content"]
        data = parse_json_object(content)
        text = str(data.get("experience") or "").strip()
        if text:
            return text
    except Exception as exc:
        logger.warning("生成优化经验失败: %s", exc)
    if notes:
        return "；".join(str(item) for item in notes[:5])
    return "这次对话术做了局部修改，用来覆盖未通过的测试样例。"


def snapshot_samples(script_name: str, collection_name: str, names: list[str]) -> list[dict]:
    if not names:
        raise ValueError("请先勾选至少一条测试样例")
    samples = []
    seen = set()
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        sample = storage.get_sample(script_name, collection_name, name)
        sample["_collection"] = collection_name
        samples.append(sample)
    return samples
