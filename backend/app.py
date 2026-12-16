"""随访话术优化的后端接口。页面通过这些地址读写话术、集合和测试。"""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

import db
import storage
from defaults import DEFAULT_SYSTEM_PROMPT, RULE_OPTIONS
from dialog import parse_transcript, turns_to_text
from engine import (
    line_changes,
    merge_sediment_guidance,
    rewrite_prompt,
    run_reply,
    snapshot_samples,
    test_sample,
)
from optimize_task import schedule_optimize_task
from test_task import schedule_test_task
from llm import ModelError

(ROOT / "data").mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[
        logging.FileHandler(ROOT / "data" / "app.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger("ai_call_opt")

app = FastAPI(title="随访话术优化")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(ValueError)
async def handle_value_error(_, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(ModelError)
async def handle_model_error(_, exc: ModelError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.get("/api/meta")
def meta():
    return {"default_system_prompt": DEFAULT_SYSTEM_PROMPT, "rules": RULE_OPTIONS}


@app.get("/api/settings")
def read_settings():
    return storage.public_settings()


@app.put("/api/settings")
def write_settings(body: dict):
    return storage.save_settings(body)


@app.post("/api/settings/test")
async def test_settings():
    settings = storage.get_settings()
    from llm import chat

    reply = await chat(settings, "你只回答：好的", "请只回答：好的", temperature=0)
    return {"ok": True, "reply": reply["content"].strip()[:80]}


@app.get("/api/scripts")
def scripts():
    return storage.list_scripts()


@app.post("/api/scripts")
def add_script(body: dict):
    return storage.create_script(body.get("name", ""), body.get("system_prompt", ""), body.get("script_prompt", ""))


@app.get("/api/scripts/{name}")
def one_script(name: str):
    return storage.get_script(name)


@app.put("/api/scripts/{name}")
def edit_script(name: str, body: dict):
    return storage.update_script(name, body)


@app.delete("/api/scripts/{name}")
def remove_script(name: str):
    storage.delete_script(name)
    return {"ok": True}


@app.get("/api/scripts/{name}/history")
def history(name: str):
    return storage.list_history(name)


@app.post("/api/scripts/{name}/history/{history_id}/restore")
def restore(name: str, history_id: str):
    return storage.restore_history(name, history_id)


@app.post("/api/scripts/{name}/apply")
def apply_prompt(name: str, body: dict):
    return storage.apply_prompt(name, body.get("script_prompt", ""), body.get("note", ""))


@app.get("/api/scripts/{name}/collections")
def collections(name: str):
    return storage.list_collections(name)


@app.post("/api/scripts/{name}/collections")
def add_collection(name: str, body: dict):
    return storage.create_collection(name, body.get("name", ""))


@app.delete("/api/scripts/{name}/collections/{collection}")
def remove_collection(name: str, collection: str):
    storage.delete_collection(name, collection)
    return {"ok": True}


@app.get("/api/scripts/{name}/collections/{collection}/samples")
def samples(name: str, collection: str, status: str | None = None, must_only: bool = False):
    return storage.list_samples(name, collection, status, must_only)


@app.post("/api/scripts/{name}/collections/{collection}/samples")
def add_sample(name: str, collection: str, body: dict):
    return storage.save_sample(name, collection, body, body.get("status") or "未测试")


@app.put("/api/scripts/{name}/collections/{collection}/samples/{sample}")
def edit_sample(name: str, collection: str, sample: str, body: dict):
    body["name"] = body.get("name") or sample
    return storage.save_sample(name, collection, body, body.get("status"))


@app.delete("/api/scripts/{name}/collections/{collection}/samples/{sample}")
def remove_sample(name: str, collection: str, sample: str):
    storage.delete_sample(name, collection, sample)
    return {"ok": True}


@app.post("/api/parse")
def parse(body: dict):
    parsed = parse_transcript(body.get("text", ""))
    turns = parsed["turns"]
    return {**parsed, "history_text": turns_to_text(turns)}


@app.get("/api/examples")
def examples():
    return storage.list_examples()


@app.get("/api/examples/{filename}")
def example_file(filename: str):
    return {"name": filename, "text": storage.read_example(filename)}


@app.post("/api/scripts/{name}/unmarked")
async def unmarked_test(name: str, body: dict):
    """未标记数据：一次最多 5 段。只返回模型下一句，不判断对错。"""
    items = body.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("请先贴上对话")
    if len(items) > 5:
        raise ValueError("未标记数据一次最多测 5 段")
    script = storage.get_script(name)
    settings = storage.get_settings()
    results = []
    for index, item in enumerate(items, start=1):
        if isinstance(item, dict):
            text = str(item.get("text") or "").strip()
            patient_name = str(item.get("patient_name") or "").strip()
            patient_info = str(item.get("patient_info") or "").strip()
        else:
            text = str(item or "").strip()
            patient_name = ""
            patient_info = ""
        if not text:
            raise ValueError(f"第 {index} 段是空的")
        try:
            parsed = parse_transcript(text)
        except ValueError as exc:
            raise ValueError(f"第 {index} 段：{exc}") from exc
        history = turns_to_text(parsed["turns"])
        started = time.perf_counter()
        try:
            reply = await run_reply(
                settings,
                script,
                script.get("script_prompt", ""),
                {
                    "history_text": history,
                    "patient_name": patient_name,
                    "patient_info": patient_info,
                },
            )
        except ModelError as exc:
            results.append({
                "index": index,
                "turns": len(parsed["turns"]),
                "ok": False,
                "text": "",
                "finished": False,
                "seconds": round(time.perf_counter() - started, 1),
                "error": str(exc),
                "prompt_tokens": None,
                "completion_tokens": None,
                "cached_tokens": None,
            })
            break
        results.append({
            "index": index,
            "turns": len(parsed["turns"]),
            "ok": bool(reply.get("ok")),
            "text": reply.get("text", ""),
            "finished": bool(reply.get("finished")),
            "seconds": round(time.perf_counter() - started, 1),
            "error": reply.get("error") or "",
            "prompt_tokens": reply.get("prompt_tokens"),
            "completion_tokens": reply.get("completion_tokens"),
            "cached_tokens": reply.get("cached_tokens"),
        })
    return {"results": results}


def _clean_label_name(value: str, empty_message: str) -> str:
    name = str(value or "").strip()
    if not name:
        raise ValueError(empty_message)
    if "/" in name or "\\" in name:
        raise ValueError("名称里不能有斜杠")
    return name


def _checked_marks(turns, marks) -> tuple[list[dict], list[dict]]:
    """一个标记点是一条测试样例。可以标在 AI 那一句，也可以标在结尾的患者那一句。"""
    if not isinstance(turns, list) or not turns:
        raise ValueError("请先导入对话")
    cleaned_turns = []
    for turn in turns:
        if not isinstance(turn, dict):
            raise ValueError("对话格式不对")
        role = turn.get("role")
        text = str(turn.get("text") or "").strip()
        if role not in ("ai", "patient") or not text:
            raise ValueError("对话格式不对")
        cleaned_turns.append({"role": role, "text": text})
    if not isinstance(marks, list) or not marks:
        raise ValueError("请至少标记一处")
    cleaned_marks = []
    seen = set()
    last = len(cleaned_turns) - 1
    for mark in marks:
        if not isinstance(mark, dict):
            raise ValueError("这一句不在对话里")
        index = mark.get("turn_index")
        if isinstance(index, bool) or not isinstance(index, int):
            raise ValueError("这一句不在对话里")
        if index < 0 or index >= len(cleaned_turns):
            raise ValueError("这一句不在对话里")
        role = cleaned_turns[index]["role"]
        if role == "patient" and index != last:
            raise ValueError("只有对话最后是患者时，才能标在患者这边")
        if role not in ("ai", "patient"):
            raise ValueError("这一句不能标记")
        if index in seen:
            raise ValueError("同一句不能标两次")
        seen.add(index)
        expected = str(mark.get("expected_text") or "").strip()
        if not expected:
            raise ValueError("请填写正确回复")
        cleaned_marks.append({
            "turn_index": index,
            "current_text": str(mark.get("current_text") or "").strip(),
            "expected_text": expected,
            "note": str(mark.get("note") or "").strip(),
            "finished": bool(mark.get("finished")),
        })
    return cleaned_turns, cleaned_marks


@app.get("/api/scripts/{name}/marked-folders")
def marked_folders(name: str):
    storage.get_script(name)
    return db.list_marked_folders(name)


@app.post("/api/scripts/{name}/marked-folders")
def add_marked_folder(name: str, body: dict):
    storage.get_script(name)
    folder_name = _clean_label_name(body.get("name", ""), "请填写文件夹名称")
    created = db.create_marked_folder(name, folder_name, storage.now_text())
    logger.info("新建标记文件夹 script=%s folder=%s", name, folder_name)
    return created


@app.delete("/api/scripts/{name}/marked-folders/{folder}")
def remove_marked_folder(name: str, folder: str):
    storage.get_script(name)
    db.delete_marked_folder(name, folder)
    logger.info("删除标记文件夹 script=%s folder=%s", name, folder)
    return {"ok": True}


@app.get("/api/scripts/{name}/marked-folders/{folder}/items")
def marked_items(name: str, folder: str, status: str = "未测试"):
    storage.get_script(name)
    return db.list_marked_items(name, folder, status)


@app.post("/api/scripts/{name}/marked-folders/{folder}/items")
def add_marked_item(name: str, folder: str, body: dict):
    storage.get_script(name)
    item_name = _clean_label_name(body.get("name", ""), "请填写名称")
    turns, marks = _checked_marks(body.get("turns"), body.get("marks"))
    created = db.create_marked_item(
        name,
        folder,
        item_name,
        turns,
        marks,
        storage.now_text(),
        patient_name=str(body.get("patient_name") or ""),
        patient_info=str(body.get("patient_info") or ""),
    )
    logger.info("保存标记 script=%s folder=%s item=%s marks=%s", name, folder, item_name, len(marks))
    return created


@app.put("/api/scripts/{name}/marked-folders/{folder}/items/{item}/labels/{label_id}")
def change_marked_sample(name: str, folder: str, item: str, label_id: int, body: dict):
    storage.get_script(name)
    if "status" in body and body.get("status") is not None and not any(
        key in body for key in ("current_text", "expected_text", "note")
    ):
        updated = db.set_marked_sample_status(
            name,
            folder,
            item,
            label_id,
            str(body.get("status") or ""),
            storage.now_text(),
        )
        logger.info(
            "移动标记样例 script=%s folder=%s item=%s label=%s status=%s",
            name,
            folder,
            item,
            label_id,
            updated["status"],
        )
        return updated
    updated = db.update_marked_sample(
        name,
        folder,
        item,
        label_id,
        str(body.get("current_text") or ""),
        str(body.get("expected_text") or ""),
        str(body.get("note") or ""),
        storage.now_text(),
        patient_name=body.get("patient_name"),
        patient_info=body.get("patient_info"),
    )
    logger.info("修改标记样例 script=%s folder=%s item=%s label=%s", name, folder, item, label_id)
    return updated


@app.delete("/api/scripts/{name}/marked-folders/{folder}/items/{item}/labels/{label_id}")
def remove_marked_sample(name: str, folder: str, item: str, label_id: int):
    storage.get_script(name)
    db.delete_marked_sample(name, folder, item, label_id)
    logger.info("删除标记样例 script=%s folder=%s item=%s label=%s", name, folder, item, label_id)
    return {"ok": True}


@app.get("/api/scripts/{name}/marked-samples")
def marked_samples(name: str):
    storage.get_script(name)
    return db.list_script_samples(name)


@app.get("/api/scripts/{name}/test-tasks")
def test_tasks(name: str):
    storage.get_script(name)
    return db.list_test_tasks(name)


@app.post("/api/scripts/{name}/test-tasks")
async def add_test_task(name: str, body: dict):
    storage.get_script(name)
    created = db.create_test_task(
        name,
        str(body.get("task_name") or ""),
        str(body.get("description") or ""),
        body.get("label_ids") or [],
        storage.now_text(),
    )
    logger.info(
        "新建测试任务 script=%s task=%s number=%s total=%s",
        name,
        created["id"],
        created["task_number"],
        created["total"],
    )
    schedule_test_task(created["id"])
    return created


@app.get("/api/scripts/{name}/test-tasks/{task_id}")
def test_task_detail(name: str, task_id: int):
    storage.get_script(name)
    return db.get_test_task(name, task_id)


@app.get("/api/optimize-tasks")
def all_optimize_tasks():
    """左侧优化菜单：看全部优化任务。"""
    return db.list_all_optimize_tasks()


@app.get("/api/scripts/{name}/optimize-tasks")
def optimize_tasks(name: str):
    storage.get_script(name)
    return db.list_optimize_tasks(name)


@app.post("/api/scripts/{name}/optimize-tasks")
async def add_optimize_task(name: str, body: dict):
    script = storage.get_script(name)
    created = db.create_optimize_task(
        name,
        str(body.get("task_name") or ""),
        str(body.get("description") or ""),
        body.get("max_rounds") if body.get("max_rounds") is not None else 3,
        body.get("samples") or [],
        script.get("script_prompt") or "",
        storage.now_text(),
        guidance_text=str(body.get("guidance_text") or ""),
    )
    logger.info(
        "新建优化任务 script=%s task=%s number=%s total=%s",
        name,
        created["id"],
        created["task_number"],
        created["total"],
    )
    schedule_optimize_task(created["id"])
    return created


@app.get("/api/scripts/{name}/optimize-tasks/{task_id}")
def optimize_task_detail(name: str, task_id: int):
    storage.get_script(name)
    return db.get_optimize_task(name, task_id)


@app.post("/api/scripts/{name}/optimize-tasks/{task_id}/apply")
def apply_optimize_task(name: str, task_id: int, body: dict | None = None):
    """用户确认后，把这次优化的最终话术指令写进当前话术。"""
    storage.get_script(name)
    body = body or {}
    detail = db.get_optimize_task(name, task_id)
    if detail["status"] != "已完成":
        raise ValueError("这次优化还没做完，不能替换话术")
    if detail["applied"]:
        raise ValueError("这次优化已经替换过话术了")
    final_prompt = (detail.get("final_prompt") or "").strip()
    if not final_prompt:
        raise ValueError("没有可替换的新话术")
    if final_prompt == (detail.get("original_prompt") or "").strip():
        raise ValueError("话术没有变化，不用替换")
    storage.apply_prompt(name, final_prompt, "换成优化后的话术")
    if body.get("save_experience"):
        db.mark_optimize_task(
            task_id,
            "已完成",
            storage.now_text(),
            save_experience=1,
        )
    return db.mark_optimize_applied(name, task_id, storage.now_text())


@app.post("/api/scripts/{name}/optimize-tasks/{task_id}/experience")
def save_optimize_experience(name: str, task_id: int, body: dict | None = None):
    """勾选是否把这次经验留下，供以后沉淀。"""
    storage.get_script(name)
    detail = db.get_optimize_task(name, task_id)
    if detail["status"] != "已完成":
        raise ValueError("这次优化还没做完")
    body = body or {}
    flag = 1 if body.get("save_experience") else 0
    db.mark_optimize_task(
        task_id,
        "已完成",
        storage.now_text(),
        save_experience=flag,
    )
    return db.get_optimize_task(name, task_id)


@app.post("/api/scripts/{name}/optimize-tasks/{task_id}/directions")
def save_optimize_directions(name: str, task_id: int, body: dict | None = None):
    """保存可编辑的修改方向列表。"""
    storage.get_script(name)
    detail = db.get_optimize_task(name, task_id)
    if detail["status"] != "已完成":
        raise ValueError("这次优化还没做完")
    body = body or {}
    return db.save_optimize_directions(
        name,
        task_id,
        body.get("directions") or [],
        storage.now_text(),
    )


@app.post("/api/scripts/{name}/optimize-tasks/{task_id}/deposit")
def deposit_optimize_directions(name: str, task_id: int, body: dict | None = None):
    """把勾选的修改方向写入本话术沉淀和/或全部话术沉淀。"""
    storage.get_script(name)
    detail = db.get_optimize_task(name, task_id)
    if detail["status"] != "已完成":
        raise ValueError("这次优化还没做完")
    body = body or {}
    raw_items = body.get("items") or []
    payload = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        payload.append({
            "text": str(raw.get("text") or ""),
            "to_script": bool(raw.get("to_script")),
            "to_global": bool(raw.get("to_global")),
            "script_name": name,
        })
    result = db.add_sediment_items(payload, storage.now_text())
    if body.get("directions") is not None:
        db.save_optimize_directions(name, task_id, body.get("directions") or [], storage.now_text())
    detail = db.get_optimize_task(name, task_id)
    return {"added": result["added"], "task": detail}


@app.get("/api/scripts/{name}/sediment")
def script_sediment(name: str):
    storage.get_script(name)
    return db.list_sediment(name)


@app.post("/api/scripts/{name}/sediment/merge")
async def merge_script_sediment(name: str):
    """新建任务时：合并本话术沉淀 + 全部话术沉淀，列成 1、2、3、4。"""
    storage.get_script(name)
    data = db.list_sediment(name)
    settings = storage.get_settings()
    guidance = await merge_sediment_guidance(
        settings,
        [item.get("text") or "" for item in data.get("script") or []],
        [item.get("text") or "" for item in data.get("global") or []],
    )
    return {"guidance": guidance, "sediment": data}


@app.post("/api/scripts/{name}/marked-folders/{folder}/items/{item}/labels/{label_id}/regenerate-reply")
async def regenerate_marked_reply(name: str, folder: str, item: str, label_id: int):
    """按当前话术重新生成现有回复，方便话术更新后改标记。"""
    script = storage.get_script(name)
    sample = db.get_marked_label_dialogue(name, folder, item, label_id)
    dialogue = (sample.get("dialogue") or "").strip()
    if not dialogue:
        raise ValueError("这条样例没有对话内容，无法生成回复")
    settings = storage.get_settings()
    started = time.perf_counter()
    reply = await run_reply(
        settings,
        script,
        script.get("script_prompt") or "",
        {
            "history_text": dialogue,
            "patient_name": sample.get("patient_name") or "",
            "patient_info": sample.get("patient_info") or "",
        },
    )
    if not reply.get("ok"):
        raise ValueError(reply.get("error") or "模型没有给出可用回复")
    return {
        "current_text": reply.get("text") or "",
        "finished": bool(reply.get("finished")),
        "seconds": round(time.perf_counter() - started, 1),
    }


@app.delete("/api/scripts/{name}/marked-folders/{folder}/items/{item}")
def remove_marked_item(name: str, folder: str, item: str):
    storage.get_script(name)
    db.delete_marked_item(name, folder, item)
    logger.info("删除标记 script=%s folder=%s item=%s", name, folder, item)
    return {"ok": True}


@app.post("/api/chat")
async def trial_chat(body: dict):
    script = storage.get_script(body.get("script_name", ""))
    settings = storage.get_settings()
    turns = body.get("turns") or []
    sample = {
        "history_text": turns_to_text(turns),
        "background": body.get("background") or "",
        "patient_name": str(body.get("patient_name") or "").strip(),
        "patient_info": str(body.get("patient_info") or "").strip(),
        "expected_finished": False,
    }
    reply = await run_reply(settings, script, script.get("script_prompt", ""), sample)
    if not reply.get("ok"):
        return {"ok": False, "error": reply.get("error") or "这一轮没有按规定格式回答", "raw": reply.get("raw", "")}
    return {"ok": True, "text": reply["text"], "finished": reply["finished"]}


@app.get("/api/scripts/{name}/collections/{collection}/last-run")
def last_run(name: str, collection: str):
    return storage.latest_run(name, collection) or {}


async def _test_names(script_name: str, collection: str, names: list[str], instruction: str | None = None):
    settings = storage.get_settings()
    script = storage.get_script(script_name)
    samples = snapshot_samples(script_name, collection, names)
    prompt = instruction if instruction is not None else script.get("script_prompt", "")
    results = []
    for sample in samples:
        results.append(await test_sample(settings, script, prompt, sample))
    return results


@app.post("/api/scripts/{name}/collections/{collection}/test")
async def test_selected(name: str, collection: str, body: dict):
    results = await _test_names(name, collection, body.get("names") or [])
    return {"results": results}


@app.post("/api/scripts/{name}/collections/{collection}/remark")
async def remark(name: str, collection: str, body: dict):
    """按当前话术重测，不改话术。"""
    results = await _test_names(name, collection, body.get("names") or [])
    return {"results": results}


@app.post("/api/scripts/{name}/collections/{collection}/optimize")
async def optimize(name: str, collection: str, body: dict):
    """先测勾选的样例，再只针对未通过的改话术并重测，直到全部通过或次数用完。"""

    async def events():
        try:
            settings = storage.get_settings()
            script = storage.get_script(name)
            names = body.get("names") or []
            max_rounds = int(body.get("max_rounds") or 3)
            max_rounds = min(max(max_rounds, 1), 10)
            samples = snapshot_samples(name, collection, names)
            by_name = {item["name"]: item for item in samples}
            original = script.get("script_prompt", "")
            current = original
            active = list(samples)
            passed_kept = []
            rounds = []
            opt_count = 0
            notes = []
            stop = ""
            while True:
                yield _event({"type": "status", "text": f"正在测试 {len(active)} 条"})
                results = []
                for sample in active:
                    yield _event({"type": "status", "text": f"正在测试「{sample['name']}」"})
                    result = await test_sample(settings, script, current, sample)
                    result["expected_text"] = sample.get("expected_text") or ""
                    result["rules"] = sample.get("rules") or []
                    results.append(result)
                    yield _event({"type": "case", "result": result})
                rounds.append({"optimize_count": opt_count, "prompt": current, "results": results})
                failed = [item for item in results if not item["passed"]]
                passed_kept.extend(item for item in results if item["passed"])
                if not failed:
                    stop = "全部通过"
                    break
                if opt_count >= max_rounds:
                    stop = "已到优化次数上限"
                    break
                yield _event({"type": "status", "text": f"正在改第 {opt_count + 1} 次话术"})
                rewritten = await rewrite_prompt(settings, current, failed, passed_kept)
                notes.extend(rewritten.get("notes") or [])
                if rewritten["new_script"] == current:
                    stop = "话术没有新的改动，已停止"
                    break
                current = rewritten["new_script"]
                opt_count += 1
                failed_names = {item["name"] for item in failed}
                active = [by_name[item_name] for item_name in failed_names if item_name in by_name]
            run = storage.save_run(name, collection, {
                "max_rounds": max_rounds,
                "optimize_count": opt_count,
                "stop_reason": stop,
                "original_prompt": original,
                "final_prompt": current,
                "notes": notes,
                "changes": line_changes(original, current),
                "rounds": rounds,
                "applied": current == original,
            })
            yield _event({"type": "done", "run": run})
        except (ValueError, ModelError) as exc:
            logger.warning("优化中断: %s", exc)
            yield _event({"type": "error", "text": str(exc)})
        except Exception as exc:
            logger.exception("优化失败")
            yield _event({"type": "error", "text": f"优化过程中出错了：{exc}"})

    return StreamingResponse(events(), media_type="text/event-stream")


def _event(data: dict) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


DIST = ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")
    guide_dir = DIST / "guide"
    if guide_dir.exists():
        app.mount("/guide", StaticFiles(directory=guide_dir), name="guide")

    @app.get("/")
    def index():
        return FileResponse(DIST / "index.html")
