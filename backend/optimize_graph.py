"""话术优化的 LangGraph 编排：ReAct 风格由模型决定下一步（测 / 改 / 停）。

硬规则仍由代码兜底：
- 第 1 轮测全部；之后测全部必测 + 仍失败的失败补测
- 改写次数不能超过 max_rounds
- 全过或到上限必须结束
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

import db
import storage
from engine import (
    judge_batch,
    line_changes,
    rewrite_prompt,
    run_reply,
    summarize_directions,
    summarize_experience,
)
from llm import ModelError, chat, parse_json_object

logger = logging.getLogger("ai_call_opt")

JUDGE_BATCH = 10
ROLE_MUST = "每次必测"
ROLE_FAIL = "只测失败"


class OptimizeState(TypedDict, total=False):
    task_id: int
    script: dict
    settings: dict
    samples: list
    latest_passed: dict  # sample_id(str) -> bool|None
    original_prompt: str
    current_prompt: str
    max_rounds: int
    opt_count: int
    round_index: int
    notes: list
    failure_summary: list
    last_failed: list
    observation: str
    thought: str
    next_action: str
    stop_reason: str
    force_finish: bool
    pending_retest: bool
    baseline_done: bool
    baseline_accuracy: str
    guidance: str
    done: bool


def _passed_map(state: OptimizeState) -> dict[int, bool | None]:
    raw = state.get("latest_passed") or {}
    out: dict[int, bool | None] = {}
    for key, value in raw.items():
        out[int(key)] = value
    return out


def _store_passed(mapping: dict[int, bool | None]) -> dict[str, bool | None]:
    return {str(key): value for key, value in mapping.items()}


def _active_samples(
    samples: list[dict],
    latest_passed: dict[int, bool | None],
    first_round: bool,
) -> list[dict]:
    if first_round:
        return list(samples)
    active = []
    for sample in samples:
        role = sample.get("role") or ""
        passed = latest_passed.get(sample["id"])
        if role == ROLE_MUST:
            active.append(sample)
        elif role == ROLE_FAIL and passed is False:
            active.append(sample)
    return active


def _accuracy_text(latest: dict[int, bool | None], samples: list[dict]) -> str:
    total = len(samples)
    if not total:
        return "0/0（—）"
    tested = [s for s in samples if latest.get(s["id"]) is not None]
    if not tested:
        return f"0/{total}（未测）"
    passed = sum(1 for s in tested if latest.get(s["id"]) is True)
    pct = round(passed * 100 / len(tested))
    return f"{passed}/{len(tested)}（{pct}%）"


def _snapshot(state: OptimizeState) -> str:
    samples = state.get("samples") or []
    latest = _passed_map(state)
    must = [s for s in samples if s.get("role") == ROLE_MUST]
    fail = [s for s in samples if s.get("role") == ROLE_FAIL]
    must_fail = sum(1 for s in must if latest.get(s["id"]) is False)
    must_pass = sum(1 for s in must if latest.get(s["id"]) is True)
    fail_fail = sum(1 for s in fail if latest.get(s["id"]) is False)
    fail_pass = sum(1 for s in fail if latest.get(s["id"]) is True)
    untested = sum(1 for s in samples if latest.get(s["id"]) is None)
    lines = [
        "流程要求：先完整测试得到当前话术正确率，再决定是否改写优化。",
        f"基线正确率：{state.get('baseline_accuracy') or '（尚未测出）'}",
        f"当前正确率：{_accuracy_text(latest, samples)}",
        f"已改写次数 opt_count={state.get('opt_count') or 0} / 上限 max_rounds={state.get('max_rounds') or 3}",
        f"测试轮次 round_index={state.get('round_index') or 0}",
        f"样例：必测 {len(must)} 条（过 {must_pass} / 挂 {must_fail}），失败补测 {len(fail)} 条（过 {fail_pass} / 挂 {fail_fail}），未测 {untested}",
        f"上一轮观察：{state.get('observation') or '（还没有）'}",
    ]
    failed = state.get("last_failed") or []
    if failed:
        lines.append("当前仍失败的样例：")
        for item in failed[:12]:
            lines.append(f"- {item.get('name')}：{item.get('reason') or '未通过'}")
    return "\n".join(lines)


def _force_action(state: OptimizeState) -> tuple[str, str] | None:
    """代码硬约束。返回 (action, thought) 或 None 表示交给模型。"""
    if state.get("force_finish"):
        return "finish", state.get("stop_reason") or "需要结束优化。"
    if state.get("pending_retest"):
        return "test", "刚改过话术，必须再测一轮。"
    latest = _passed_map(state)
    samples = state.get("samples") or []
    opt_count = int(state.get("opt_count") or 0)
    max_rounds = int(state.get("max_rounds") or 3)
    round_index = int(state.get("round_index") or 0)
    tested_any = any(value is not None for value in latest.values())
    # round_index 在每轮 test 后会 +1；未测过时用 first_round
    first_round = not tested_any
    active = _active_samples(samples, latest, first_round=first_round)
    failed_ids = [sid for sid, value in latest.items() if value is False]
    all_known_pass = tested_any and not failed_ids

    if not tested_any or not state.get("baseline_done"):
        return "test", "第一步：先完整测试，得到当前话术正确率，再优化。"
    if all_known_pass or not active:
        return "finish", "当前没有需要继续测的失败样例，可以结束。"
    if opt_count >= max_rounds and failed_ids:
        return "finish", "改写次数已到上限，必须结束。"
    return None


def _trace(task_id: int, kind: str, text: str) -> None:
    db.append_optimize_trace(task_id, kind, text, storage.now_text())


async def decide_node(state: OptimizeState) -> dict[str, Any]:
    forced = _force_action(state)
    if forced:
        action, thought = forced
        logger.info("优化决策(硬规则) task=%s action=%s", state.get("task_id"), action)
        _trace(state["task_id"], "决策", f"{action}：{thought}")
        return {
            "thought": thought,
            "next_action": action,
            "notes": list(state.get("notes") or []) + [f"决策：{action}（{thought}）"],
        }

    settings = state["settings"]
    system = (
        "你是随访话术优化的调度员，采用 ReAct：先简短思考，再选下一步动作。"
        "只输出 JSON："
        '{"thought":"一两句思考","action":"test或rewrite或finish","reason":"为什么选这个"}。'
        "固定流程：第一步必须先测试，得到当前话术正确率；看过正确率后，若有失败且次数未满再 rewrite；"
        "改完话术后要再 test；已经全过或改无可改 → finish。"
        "动作含义："
        "test=按规则跑一轮测试；"
        "rewrite=根据失败样例小改话术指令；"
        "finish=结束优化。"
        "不要输出其它文字。"
    )
    user = (
        "当前状态：\n"
        f"{_snapshot(state)}\n\n"
        "请决定下一步。"
    )
    try:
        content = (await chat(settings, system, user, temperature=0.2))["content"]
        data = parse_json_object(content)
        action = str(data.get("action") or "").strip().lower()
        thought = str(data.get("thought") or data.get("reason") or "").strip() or "模型已决策"
        if action not in {"test", "rewrite", "finish"}:
            action = "test"
            thought = f"模型动作无效，改成测试。原思考：{thought}"
    except Exception as exc:
        logger.warning("优化决策失败，回退为测试: %s", exc)
        action = "test"
        thought = "决策模型失败，先再测一轮。"

    # 决策后再挡一层非法动作
    latest = _passed_map(state)
    failed_ids = [sid for sid, value in latest.items() if value is False]
    opt_count = int(state.get("opt_count") or 0)
    max_rounds = int(state.get("max_rounds") or 3)
    if action == "rewrite" and not state.get("baseline_done"):
        action = "test"
        thought = "还没测出基线正确率，不能先改写，改为测试。"
    if action == "rewrite" and not failed_ids:
        action = "test"
        thought = "没有失败样例，不能改写，改为测试。"
    if action == "rewrite" and opt_count >= max_rounds:
        action = "finish"
        thought = "改写次数已满，改为结束。"

    logger.info("优化决策(模型) task=%s action=%s thought=%s", state.get("task_id"), action, thought[:80])
    notes = list(state.get("notes") or [])
    notes.append(f"决策：{action}（{thought}）")
    _trace(state["task_id"], "决策", f"{action}：{thought}")
    return {"thought": thought, "next_action": action, "notes": notes}


async def test_node(state: OptimizeState) -> dict[str, Any]:
    task_id = state["task_id"]
    script = state["script"]
    current = state["current_prompt"]
    samples = list(state.get("samples") or [])
    latest = _passed_map(state)
    round_index = int(state.get("round_index") or 0)
    opt_count = int(state.get("opt_count") or 0)
    tested_any = any(value is not None for value in latest.values())
    first_round = not tested_any
    active = _active_samples(samples, latest, first_round=first_round)

    db.mark_optimize_task(task_id, "测试中", storage.now_text())
    if not active:
        _trace(task_id, "测试", "没有可测样例，准备结束。")
        return {
            "observation": "没有可测样例。",
            "last_failed": [],
            "stop_reason": "全部通过",
            "next_action": "finish",
        }

    _trace(
        task_id,
        "测试",
        f"开始第 {round_index + 1} 轮，测 {len(active)} 条"
        + ("（基线测试）" if not state.get("baseline_done") else ""),
    )
    round_id = db.create_optimize_round(
        task_id,
        round_index,
        current,
        opt_count,
        storage.now_text(),
    )
    round_results = await _run_round(script, current, active, task_id, round_id)
    by_id = {row["id"]: row for row in samples}
    failed = []
    failure_summary = list(state.get("failure_summary") or [])
    for item in round_results:
        sample = by_id[item["sample_id"]]
        latest[sample["id"]] = item["passed"]
        if item["passed"]:
            continue
        failed.append({
            "name": sample["sample_name"],
            "reply_text": item["reply_text"],
            "reply_finished": False,
            "reason": item["reason"],
            "expected_text": sample.get("expected_text") or "",
            "note": sample.get("note") or "",
            "rules": [],
        })
        failure_summary.append(f"{sample['sample_name']}：{item['reason'] or '未通过'}")

    pass_n = sum(1 for item in round_results if item["passed"])
    fail_n = len(round_results) - pass_n
    accuracy = _accuracy_text(latest, samples)
    was_baseline = not state.get("baseline_done")
    if was_baseline:
        observation = (
            f"基线测试完成。当前话术正确率 {accuracy}。"
            f"本轮通过 {pass_n}，未通过 {fail_n}。"
        )
    else:
        observation = (
            f"第 {round_index + 1} 轮测完：正确率 {accuracy}；"
            f"通过 {pass_n}，未通过 {fail_n}。"
        )
    samples = db.list_optimize_samples(task_id)
    notes = list(state.get("notes") or [])
    result: dict[str, Any] = {
        "latest_passed": _store_passed(latest),
        "last_failed": failed,
        "failure_summary": failure_summary,
        "observation": observation,
        "samples": samples,
        "round_index": round_index + 1,
        "pending_retest": False,
        "baseline_done": True,
    }
    _trace(task_id, "测试结果", observation)
    if was_baseline:
        result["baseline_accuracy"] = accuracy
        notes.append(f"基线正确率：{accuracy}")
        result["notes"] = notes
        db.mark_optimize_task(
            task_id,
            "测试中",
            storage.now_text(),
            notes_json=json.dumps(notes, ensure_ascii=False),
        )
    return result


async def rewrite_node(state: OptimizeState) -> dict[str, Any]:
    task_id = state["task_id"]
    settings = state["settings"]
    current = state["current_prompt"]
    samples = state.get("samples") or []
    latest = _passed_map(state)
    failed = list(state.get("last_failed") or [])
    opt_count = int(state.get("opt_count") or 0)
    notes = list(state.get("notes") or [])

    if not failed:
        return {"observation": "没有失败样例，跳过改写。"}

    db.mark_optimize_task(task_id, "改写中", storage.now_text())
    _trace(task_id, "改写", f"根据 {len(failed)} 条失败样例改话术（第 {opt_count + 1} 次）")
    pass_pool = []
    for sample in samples:
        if latest.get(sample["id"]):
            pass_pool.append({
                "name": sample["sample_name"],
                "reply_text": sample.get("latest_reply") or "",
                "expected_text": sample.get("expected_text") or "",
            })

    try:
        rewritten = await rewrite_prompt(
            settings,
            current,
            failed,
            pass_pool,
            guidance=str(state.get("guidance") or ""),
        )
    except Exception as exc:
        logger.warning("改写失败 task=%s error=%s", task_id, exc)
        message = str(exc) or "改写失败"
        _trace(task_id, "改写失败", message)
        notes.append(f"改写失败：{message}")
        # 不中断整次任务：记下来，回到决策；若次数已满则结束
        if opt_count >= int(state.get("max_rounds") or 3):
            return {
                "observation": f"改写失败：{message}",
                "notes": notes,
                "force_finish": True,
                "stop_reason": "改写失败且已到优化次数上限",
            }
        return {
            "observation": f"改写失败：{message}。将重新决策。",
            "notes": notes,
        }

    direction = (rewritten.get("direction") or "").strip()
    if direction:
        notes.append(f"第 {opt_count + 1} 次优化方向：{direction}")
    notes.extend(rewritten.get("notes") or [])

    new_script = rewritten["new_script"]
    if new_script == current:
        _trace(task_id, "改写", "模型没有给出新的话术改动")
        return {
            "observation": "模型没有给出新的话术改动。",
            "stop_reason": "话术没有新的改动，已停止",
            "notes": notes,
            "force_finish": True,
            "thought": "话术无变化，应结束",
        }

    opt_count += 1
    db.mark_optimize_task(
        task_id,
        "改写中",
        storage.now_text(),
        optimize_count=opt_count,
        final_prompt=new_script,
        notes_json=json.dumps(notes, ensure_ascii=False),
    )
    observation = f"已完成第 {opt_count} 次改写。方向：{direction or '（无）'}"
    _trace(task_id, "改写完成", observation)
    return {
        "current_prompt": new_script,
        "opt_count": opt_count,
        "notes": notes,
        "observation": observation,
        "pending_retest": True,
    }


async def finish_node(state: OptimizeState) -> dict[str, Any]:
    task_id = state["task_id"]
    settings = state["settings"]
    original = state.get("original_prompt") or ""
    current = state.get("current_prompt") or ""
    notes = list(state.get("notes") or [])
    failure_summary = list(state.get("failure_summary") or [])
    opt_count = int(state.get("opt_count") or 0)
    stop = (state.get("stop_reason") or "").strip()
    latest = _passed_map(state)
    samples = state.get("samples") or []

    if not stop:
        failed = [s for s in samples if latest.get(s["id"]) is False]
        if not failed and any(latest.get(s["id"]) is True for s in samples):
            stop = "全部通过"
        elif opt_count >= int(state.get("max_rounds") or 3):
            stop = "已到优化次数上限"
        else:
            stop = state.get("thought") or "模型决定结束"

    changes = line_changes(original, current)
    experience = await summarize_experience(
        settings,
        original,
        current,
        changes,
        notes,
        failure_summary,
    )
    directions = await summarize_directions(
        settings,
        original,
        current,
        changes,
        notes,
        failure_summary,
        opt_count,
    )
    db.mark_optimize_task(
        task_id,
        "已完成",
        storage.now_text(),
        "",
        optimize_count=opt_count,
        stop_reason=stop,
        original_prompt=original,
        final_prompt=current,
        notes_json=json.dumps(notes, ensure_ascii=False),
        changes_json=json.dumps(changes, ensure_ascii=False),
        experience=experience,
        directions_json=json.dumps(directions, ensure_ascii=False),
    )
    _trace(task_id, "结束", stop)
    logger.info(
        "优化任务完成(LangGraph) task=%s stop=%s optimize_count=%s",
        task_id,
        stop,
        opt_count,
    )
    return {"done": True, "stop_reason": stop}


def route_after_decide(state: OptimizeState) -> Literal["test", "rewrite", "finish"]:
    action = (state.get("next_action") or "finish").strip().lower()
    if action in {"test", "rewrite", "finish"}:
        return action  # type: ignore[return-value]
    return "finish"


def build_optimize_graph():
    graph = StateGraph(OptimizeState)
    graph.add_node("decide", decide_node)
    graph.add_node("test", test_node)
    graph.add_node("rewrite", rewrite_node)
    graph.add_node("finish", finish_node)
    graph.add_edge(START, "decide")
    graph.add_conditional_edges(
        "decide",
        route_after_decide,
        {"test": "test", "rewrite": "rewrite", "finish": "finish"},
    )
    graph.add_edge("test", "decide")
    graph.add_edge("rewrite", "decide")
    graph.add_edge("finish", END)
    return graph.compile()


_GRAPH = None


def get_optimize_graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_optimize_graph()
    return _GRAPH


async def run_optimize_graph(initial: OptimizeState) -> OptimizeState:
    graph = get_optimize_graph()
    max_rounds = int(initial.get("max_rounds") or 3)
    # 决策+测+改，每轮大约 2～3 个节点；留足余量
    limit = max(20, max_rounds * 6 + 10)
    result = await graph.ainvoke(initial, config={"recursion_limit": limit})
    return result  # type: ignore[return-value]


async def _run_round(
    script: dict,
    instruction: str,
    active: list[dict],
    task_id: int,
    round_id: int,
) -> list[dict]:
    pending: list[dict] = []
    results: list[dict] = []
    for sample in active:
        db.save_optimize_sample_latest(sample["id"], "测试中")
        reply, seconds, failed = await _ask_one(script, instruction, sample)
        if failed:
            item = {
                "sample_id": sample["id"],
                "label_id": sample["label_id"],
                "passed": False,
                "reply_text": reply.get("text") or "",
                "reason": failed,
                "seconds": seconds,
                "status": "测试失败",
            }
            _persist_one(task_id, round_id, sample, item)
            results.append(item)
            continue
        db.save_optimize_sample_latest(
            sample["id"],
            "待评价",
            reply_text=reply.get("text") or "",
            seconds=seconds,
        )
        pending.append({
            "id": sample["id"],
            "label_id": sample["label_id"],
            "sample": sample,
            "dialogue": sample["dialogue_text"],
            "reply": reply.get("text") or "",
            "expected": sample["expected_text"],
            "note": sample.get("note") or "",
            "seconds": seconds,
        })
        if len(pending) >= JUDGE_BATCH:
            results.extend(await _judge_pending(task_id, round_id, pending))
            pending = []
    if pending:
        results.extend(await _judge_pending(task_id, round_id, pending))
    return results


async def _ask_one(script: dict, instruction: str, sample: dict) -> tuple[dict, float | None, str]:
    started = time.perf_counter()
    try:
        settings = storage.get_settings()
        reply = await run_reply(
            settings,
            script,
            instruction,
            {
                "history_text": sample["dialogue_text"],
                "background": "",
                "patient_name": sample.get("patient_name") or "",
                "patient_info": sample.get("patient_info") or "",
            },
        )
    except ModelError as exc:
        return {}, _seconds(started), str(exc)
    except Exception as exc:
        logger.warning("优化样例失败 sample=%s error=%s", sample.get("sample_name"), exc)
        return {}, _seconds(started), "这一条测试失败了"
    seconds = _seconds(started)
    if not reply.get("ok"):
        return reply, seconds, reply.get("error") or "这一轮没有按规定格式回答"
    text = (reply.get("text") or "").strip()
    if not text:
        return reply, seconds, "模型没有说出内容"
    limit = int(storage.get_settings().get("max_reply_chars") or 100)
    if len(text) > limit:
        return reply, seconds, f"超过字数上限，这一句有 {len(text)} 字，上限是 {limit}。"
    return reply, seconds, ""


async def _judge_pending(task_id: int, round_id: int, pending: list[dict]) -> list[dict]:
    db.mark_optimize_task(task_id, "评价中", storage.now_text())
    settings = storage.get_settings()
    try:
        verdicts = await judge_batch(settings, pending)
    except Exception as exc:
        logger.warning("优化一批评价失败，改成一条一条评: %s", exc)
        verdicts = {}
        for item in pending:
            try:
                one = await judge_batch(settings, [item])
                verdicts[item["id"]] = one[item["id"]]
            except Exception as one_exc:
                logger.warning("优化单条评价失败 sample=%s error=%s", item["id"], one_exc)
                verdicts[item["id"]] = {"passed": False, "reason": "这次评价没有返回清楚的结果"}
    results = []
    for item in pending:
        verdict = verdicts.get(item["id"]) or {"passed": False, "reason": "这次评价没有返回这一条"}
        result = {
            "sample_id": item["id"],
            "label_id": item["label_id"],
            "passed": bool(verdict["passed"]),
            "reply_text": item["reply"],
            "reason": verdict.get("reason") or "",
            "seconds": item.get("seconds"),
            "status": "通过" if verdict["passed"] else "未通过",
        }
        _persist_one(task_id, round_id, item["sample"], result)
        results.append(result)
    return results


def _persist_one(task_id: int, round_id: int, sample: dict, item: dict) -> None:
    now = storage.now_text()
    db.save_optimize_sample_latest(
        sample["id"],
        item["status"],
        reply_text=item.get("reply_text") or "",
        reason=item.get("reason") or "",
        seconds=item.get("seconds"),
        passed=bool(item.get("passed")),
    )
    db.save_optimize_round_result(
        round_id,
        sample["id"],
        bool(item.get("passed")),
        item.get("reply_text") or "",
        item.get("reason") or "",
        item.get("seconds"),
        item.get("status") or "",
    )
    db.apply_test_result_to_label(sample["label_id"], bool(item.get("passed")), now)
    logger.info(
        "优化任务样例 task=%s sample=%s status=%s",
        task_id,
        sample.get("sample_name"),
        item.get("status"),
    )


def _seconds(started: float) -> float:
    seconds = round(time.perf_counter() - started, 1)
    return seconds or 0.1
