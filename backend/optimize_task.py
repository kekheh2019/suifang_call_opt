"""优化任务入口：后台排队后交给 LangGraph（ReAct 决策）执行。"""

from __future__ import annotations

import asyncio
import json
import logging

import db
import storage
from llm import ModelError
from optimize_graph import run_optimize_graph

logger = logging.getLogger("ai_call_opt")

RUN_TASKS = True
_lock = asyncio.Lock()


def schedule_optimize_task(task_id: int) -> None:
    if not RUN_TASKS:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(run_optimize_task(task_id))


async def run_optimize_task(task_id: int) -> None:
    """同一时间只跑一个优化任务。编排由 LangGraph 完成。"""
    async with _lock:
        task = db.optimize_task_row(task_id)
        if not task or task["status"] != "排队中":
            return
        script_name = task["script_name"]
        try:
            script = storage.get_script(script_name)
        except ValueError as exc:
            db.mark_optimize_task(task_id, "已中断", storage.now_text(), str(exc))
            return

        samples = db.list_optimize_samples(task_id)
        if not samples:
            db.mark_optimize_task(task_id, "已中断", storage.now_text(), "这次优化没有样例")
            return

        settings = storage.get_settings()
        original = task.get("original_prompt") or script.get("script_prompt") or ""
        max_rounds = int(task.get("max_rounds") or 3)
        guidance = (task.get("guidance_text") or "").strip()

        logger.info(
            "优化任务开始(LangGraph) task=%s total=%s max_rounds=%s",
            task_id,
            len(samples),
            max_rounds,
        )
        db.mark_optimize_task(
            task_id,
            "测试中",
            storage.now_text(),
            "",
            original_prompt=original,
            final_prompt=original,
        )

        initial = {
            "task_id": task_id,
            "script": script,
            "settings": settings,
            "samples": samples,
            "latest_passed": {str(row["id"]): None for row in samples},
            "original_prompt": original,
            "current_prompt": original,
            "max_rounds": max_rounds,
            "opt_count": 0,
            "round_index": 0,
            "notes": [],
            "failure_summary": [],
            "last_failed": [],
            "observation": "",
            "thought": "",
            "next_action": "test",
            "stop_reason": "",
            "force_finish": False,
            "pending_retest": False,
            "baseline_done": False,
            "baseline_accuracy": "",
            "guidance": guidance,
            "done": False,
        }

        db.append_optimize_trace(task_id, "开始", f"开始优化，最多改写 {max_rounds} 次", storage.now_text())
        try:
            await run_optimize_graph(initial)
            # finish 节点会写入已完成；若图异常退出但未 finish，标中断
            row = db.optimize_task_row(task_id)
            if row and row["status"] not in {"已完成", "已中断"}:
                db.append_optimize_trace(task_id, "中断", "优化图没有正常结束", storage.now_text())
                db.mark_optimize_task(
                    task_id,
                    "已中断",
                    storage.now_text(),
                    "优化图没有正常结束",
                    final_prompt=row.get("final_prompt") or original,
                )
        except ModelError as exc:
            logger.warning("优化任务中断 task=%s error=%s", task_id, exc)
            row = db.optimize_task_row(task_id) or {}
            db.append_optimize_trace(task_id, "中断", str(exc), storage.now_text())
            db.mark_optimize_task(
                task_id,
                "已中断",
                storage.now_text(),
                str(exc),
                optimize_count=int(row.get("optimize_count") or 0),
                final_prompt=row.get("final_prompt") or original,
                notes_json=row.get("notes_json") or "[]",
            )
        except Exception as exc:
            logger.exception("优化任务失败 task=%s", task_id)
            row = db.optimize_task_row(task_id) or {}
            notes = row.get("notes_json") or "[]"
            try:
                json.loads(notes)
            except Exception:
                notes = "[]"
            reason = str(exc).strip() or "这次优化中途停了"
            if "JSON" in reason or "json" in reason:
                reason = "改写话术时模型返回格式坏了，任务中断。请再开一次优化。"
            db.append_optimize_trace(task_id, "中断", reason, storage.now_text())
            db.mark_optimize_task(
                task_id,
                "已中断",
                storage.now_text(),
                reason,
                optimize_count=int(row.get("optimize_count") or 0),
                final_prompt=row.get("final_prompt") or original,
                notes_json=notes,
            )
