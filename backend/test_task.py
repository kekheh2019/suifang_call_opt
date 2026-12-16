"""测试任务在后台一条一条跑。评价凑够一批再一起看。"""

from __future__ import annotations

import asyncio
import logging
import time

import db
import storage
from engine import judge_batch, run_reply
from llm import ModelError

logger = logging.getLogger("ai_call_opt")

# 接口检查时关掉，避免真的去问模型。
RUN_TASKS = True
JUDGE_BATCH = 10
_lock = asyncio.Lock()


def schedule_test_task(task_id: int) -> None:
    if not RUN_TASKS:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(run_test_task(task_id))


async def run_test_task(task_id: int) -> None:
    """同一时间只跑一个任务。任务里面的样例也是一条接一条测。"""
    async with _lock:
        waiting = db.task_samples_waiting(task_id)
        if not waiting or waiting[0]["task_status"] != "排队中":
            return
        script_name = waiting[0]["script_name"]
        try:
            script = storage.get_script(script_name)
        except ValueError as exc:
            db.mark_task(task_id, "已中断", storage.now_text(), str(exc))
            return
        logger.info("测试任务开始 task=%s total=%s", task_id, len(waiting))
        db.mark_task(task_id, "测试中", storage.now_text(), "")
        pending: list[dict] = []
        try:
            for sample in waiting:
                reply, seconds, failed = await _ask_one(script, sample)
                if failed:
                    now = storage.now_text()
                    db.save_task_sample(
                        task_id,
                        sample["id"],
                        now,
                        "测试中",
                        "测试失败",
                        reply_text=reply.get("text") or "",
                        seconds=seconds,
                        reason=failed,
                    )
                    db.apply_test_result_to_label(sample["label_id"], False, now)
                    logger.info(
                        "测试任务样例 task=%s sample=%s 耗时=%s秒 status=失败",
                        task_id,
                        sample["sample_name"],
                        seconds,
                    )
                    continue
                db.save_task_sample(
                    task_id,
                    sample["id"],
                    storage.now_text(),
                    "测试中",
                    "待评价",
                    reply_text=reply.get("text") or "",
                    seconds=seconds,
                )
                logger.info(
                    "测试任务样例 task=%s sample=%s 耗时=%s秒 status=待评价",
                    task_id,
                    sample["sample_name"],
                    seconds,
                )
                pending.append({
                    "id": sample["id"],
                    "label_id": sample["label_id"],
                    "dialogue": sample["dialogue_text"],
                    "reply": reply.get("text") or "",
                    "expected": sample["expected_text"],
                    "note": sample["note"],
                })
                if len(pending) >= JUDGE_BATCH:
                    await _judge_pending(task_id, pending)
                    pending = []
            if pending:
                await _judge_pending(task_id, pending)
            db.mark_task(task_id, "已完成", storage.now_text(), "")
            logger.info("测试任务完成 task=%s", task_id)
        except Exception:
            logger.exception("测试任务中断 task=%s", task_id)
            db.mark_task(task_id, "已中断", storage.now_text(), "这次测试中途停了")


async def _ask_one(script: dict, sample: dict) -> tuple[dict, float | None, str]:
    started = time.perf_counter()
    try:
        settings = storage.get_settings()
        reply = await run_reply(
            settings,
            script,
            script.get("script_prompt") or "",
            {
                "history_text": sample["dialogue_text"],
                "background": "",
                "patient_name": sample.get("patient_name") or "",
                "patient_info": sample.get("patient_info") or "",
            },
        )
    except ModelError as exc:
        seconds = _seconds(started)
        return {}, seconds, str(exc)
    except Exception as exc:
        logger.warning("测试样例失败 sample=%s error=%s", sample["sample_name"], exc)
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


async def _judge_pending(task_id: int, pending: list[dict]) -> None:
    db.mark_task(task_id, "评价中", storage.now_text())
    logger.info("测试任务评价 task=%s count=%s", task_id, len(pending))
    settings = storage.get_settings()
    try:
        verdicts = await judge_batch(settings, pending)
    except Exception as exc:
        logger.warning("一批评价失败，改成一条一条评: %s", exc)
        verdicts = {}
        for item in pending:
            try:
                one = await judge_batch(settings, [item])
                verdicts[item["id"]] = one[item["id"]]
            except Exception as one_exc:
                logger.warning("单条评价失败 sample=%s error=%s", item["id"], one_exc)
                verdicts[item["id"]] = {"passed": False, "reason": "这次评价没有返回清楚的结果"}
    for item in pending:
        verdict = verdicts.get(item["id"]) or {"passed": False, "reason": "这次评价没有返回这一条"}
        now = storage.now_text()
        db.save_task_sample(
            task_id,
            item["id"],
            now,
            "评价中",
            "通过" if verdict["passed"] else "未通过",
            reply_text=item["reply"],
            reason=verdict["reason"],
        )
        db.apply_test_result_to_label(item["label_id"], bool(verdict["passed"]), now)


def _seconds(started: float) -> float:
    seconds = round(time.perf_counter() - started, 1)
    return seconds or 0.1
