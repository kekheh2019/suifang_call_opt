"""检查注册、重名，以及样例会进当前集合的「未测试」文件夹。"""

import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from app import app
import storage
import db
import optimize_task as opt_runner
import test_task as task_runner
from engine import verdicts_from_judge_json

task_runner.RUN_TASKS = False
opt_runner.RUN_TASKS = False

client = TestClient(app)
SCRIPT = "接口测试话术"
COLLECTION = "第一批"


def main():
    if storage._script_dir(SCRIPT).exists():
        client.delete(f"/api/scripts/{SCRIPT}")
    created = client.post("/api/scripts", json={
        "name": SCRIPT,
        "system_prompt": "",
        "script_prompt": "先问恢复情况，一次只问一个问题。",
    })
    assert created.status_code == 200, created.text
    assert "{max_reply_chars}" in created.json()["system_prompt"]
    again = client.post("/api/scripts", json={
        "name": SCRIPT,
        "script_prompt": "另一套",
    })
    assert again.status_code == 400
    assert again.json()["detail"] == "这个名称已经有了"
    made = client.post(f"/api/scripts/{SCRIPT}/collections", json={"name": COLLECTION})
    assert made.status_code == 200, made.text
    parsed = client.post("/api/parse", json={"text": "AI：您好\n患者：方便\nAI：伤口疼吗？"})
    assert parsed.status_code == 200, parsed.text
    turns = parsed.json()["turns"]
    assert turns[2]["role"] == "ai"
    saved = client.post(f"/api/scripts/{SCRIPT}/collections/{COLLECTION}/samples", json={
        "name": "伤口这一句",
        "history_text": "AI：您好\n患者：方便",
        "original_text": "伤口疼吗？",
        "expected_text": "伤口现在疼得厉害吗？",
        "expected_finished": False,
        "status": "未测试",
    })
    assert saved.status_code == 200, saved.text
    folder = storage._collection_dir(SCRIPT, COLLECTION) / "未测试" / "伤口这一句.json"
    assert folder.exists()
    listed = client.get(f"/api/scripts/{SCRIPT}/collections/{COLLECTION}/samples", params={"status": "未测试"})
    assert any(item["name"] == "伤口这一句" for item in listed.json())
    too_many = client.post(f"/api/scripts/{SCRIPT}/unmarked", json={"items": ["AI：您好"] * 6})
    assert too_many.status_code == 400
    assert "最多测 5 段" in too_many.json()["detail"]
    empty = client.post(f"/api/scripts/{SCRIPT}/unmarked", json={"items": ["  "]})
    assert empty.status_code == 400
    assert "第 1 段是空的" in empty.json()["detail"]
    folder = client.post(f"/api/scripts/{SCRIPT}/marked-folders", json={"name": "第一批标记"})
    assert folder.status_code == 200, folder.text
    duplicate_folder = client.post(f"/api/scripts/{SCRIPT}/marked-folders", json={"name": "第一批标记"})
    assert duplicate_folder.status_code == 400
    assert duplicate_folder.json()["detail"] == "这个名称已经有了"
    no_mark = client.post(f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items", json={
        "name": "空标记",
        "turns": turns,
        "marks": [],
    })
    assert no_mark.status_code == 400
    assert "至少标记" in no_mark.json()["detail"]
    middle_patient = client.post(f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items", json={
        "name": "标在中间的患者",
        "turns": turns,
        "marks": [{"turn_index": 1, "expected_text": "不应该标在这里", "finished": False}],
    })
    assert middle_patient.status_code == 400
    assert "最后是患者" in middle_patient.json()["detail"]
    saved_mark = client.post(f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items", json={
        "name": "伤口这一句标记",
        "turns": turns,
        "marks": [{
            "turn_index": 2,
            "current_text": "伤口疼吗？",
            "expected_text": "伤口现在还疼吗？",
            "note": "问得太短",
            "finished": False,
        }],
    })
    assert saved_mark.status_code == 200, saved_mark.text
    ended_on_patient = client.post(f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items", json={
        "name": "停在患者",
        "turns": [{"role": "ai", "text": "您好"}, {"role": "patient", "text": "不方便"}],
        "marks": [{
            "turn_index": 1,
            "current_text": "",
            "expected_text": "那我改天再打给您",
            "note": "患者这句之后还没有 AI",
            "finished": False,
        }],
    })
    assert ended_on_patient.status_code == 200, ended_on_patient.text
    assert saved_mark.json()["mark_count"] == 1
    folders = client.get(f"/api/scripts/{SCRIPT}/marked-folders")
    assert any(item["name"] == "默认" for item in folders.json())
    blocked = client.delete(f"/api/scripts/{SCRIPT}/marked-folders/默认")
    assert blocked.status_code == 400
    assert "不能删除" in blocked.json()["detail"]
    listed_marks = client.get(f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items")
    assert listed_marks.json()["counts"]["未测试"] == 2
    assert listed_marks.json()["next_number"] == 1
    assert any(item["name"] == "伤口这一句标记" for item in listed_marks.json()["items"])
    samples = listed_marks.json()["samples"]
    wound = next(item for item in samples if item["sample_name"] == "伤口这一句标记-1")
    assert wound["dialogue"] == "AI：您好\n患者：方便"
    assert wound["current_text"] == "伤口疼吗？"
    assert wound["expected_text"] == "伤口现在还疼吗？"
    assert wound["note"] == "问得太短"
    ended = next(item for item in samples if item["item_name"] == "停在患者")
    assert ended["sample_name"] == "停在患者-1"
    assert ended["dialogue"] == "AI：您好\n患者：不方便"
    assert ended["current_text"] == ""
    empty_reply = client.put(
        f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items/伤口这一句标记/labels/{wound['id']}",
        json={"current_text": "伤口疼吗？", "expected_text": "  ", "note": "问得太短"},
    )
    assert empty_reply.status_code == 400
    assert "正确回复不能为空" in empty_reply.json()["detail"]
    changed = client.put(
        f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items/伤口这一句标记/labels/{wound['id']}",
        json={"current_text": "伤口现在疼吗？", "expected_text": "伤口还疼得厉害吗？", "note": "改过了"},
    )
    assert changed.status_code == 200, changed.text
    listed_again = client.get(f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items")
    wound_again = next(item for item in listed_again.json()["samples"] if item["id"] == wound["id"])
    assert wound_again["current_text"] == "伤口现在疼吗？"
    assert wound_again["expected_text"] == "伤口还疼得厉害吗？"
    assert wound_again["note"] == "改过了"
    assert wound_again["dialogue"] == "AI：您好\n患者：方便"
    assert saved_mark.json()["status"] == "未测试"
    picked = client.get(f"/api/scripts/{SCRIPT}/marked-samples")
    assert picked.status_code == 200, picked.text
    picked_names = {item["folder_name"] for item in picked.json()}
    assert picked_names == {"第一批标记"}
    label_ids = [item["id"] for item in picked.json()]
    assert len(label_ids) == 2
    empty_task = client.post(f"/api/scripts/{SCRIPT}/test-tasks", json={"task_name": "空", "label_ids": []})
    assert empty_task.status_code == 400
    assert "至少选择" in empty_task.json()["detail"]
    no_name = client.post(f"/api/scripts/{SCRIPT}/test-tasks", json={"task_name": "  ", "label_ids": label_ids})
    assert no_name.status_code == 400
    assert "测试名称" in no_name.json()["detail"]
    too_many = client.post(
        f"/api/scripts/{SCRIPT}/test-tasks",
        json={"task_name": "太多", "label_ids": list(range(1, 52))},
    )
    assert too_many.status_code == 400
    assert "50" in too_many.json()["detail"]
    made_task = client.post(
        f"/api/scripts/{SCRIPT}/test-tasks",
        json={"task_name": "第一批抽测", "description": "接口检查", "label_ids": label_ids},
    )
    assert made_task.status_code == 200, made_task.text
    assert made_task.json()["status"] == "排队中"
    assert made_task.json()["total"] == 2
    assert made_task.json()["task_number"] == 1
    assert made_task.json()["task_name"] == "第一批抽测"
    assert made_task.json()["description"] == "接口检查"
    assert made_task.json()["samples"][0]["status"] == "等待"
    assert made_task.json()["samples"][0]["origin_status"] == "未测试"
    assert "current_text" in made_task.json()["samples"][0]
    listed_tasks = client.get(f"/api/scripts/{SCRIPT}/test-tasks")
    assert listed_tasks.status_code == 200
    assert listed_tasks.json()["next_number"] == 2
    assert listed_tasks.json()["tasks"][0]["id"] == made_task.json()["id"]
    wound_pick = next(item for item in picked.json() if item["sample_name"].endswith("-1") and "伤口" in item["sample_name"])
    assert wound_pick["current_text"] == "伤口现在疼吗？"
    moved = client.put(
        f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items/伤口这一句标记/labels/{wound['id']}",
        json={"status": "建议必测"},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["status"] == "建议必测"
    listed_must = client.get(f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items", params={"status": "建议必测"})
    assert any(item["id"] == wound["id"] for item in listed_must.json()["samples"])
    listed_untested = client.get(f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items", params={"status": "未测试"})
    assert listed_untested.json()["counts"]["建议必测"] == 1
    assert all(item["id"] != wound["id"] for item in listed_untested.json()["samples"])
    db.apply_test_result_to_label(wound["id"], True, "2026-12-16 12:00:00")
    still_must = client.get(f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items", params={"status": "建议必测"})
    assert any(item["id"] == wound["id"] for item in still_must.json()["samples"])
    ended_id = ended["id"]
    db.apply_test_result_to_label(ended_id, False, "2026-12-16 12:00:00")
    failed_list = client.get(f"/api/scripts/{SCRIPT}/marked-folders/第一批标记/items", params={"status": "测试未通过"})
    assert any(item["id"] == ended_id for item in failed_list.json()["samples"])
    judged = verdicts_from_judge_json(
        {"items": [{"id": 3, "passed": False, "reason": "问漏了"}, {"id": 8, "passed": True, "reason": "意思对"}]},
        [3, 8],
    )
    assert judged[3]["passed"] is False
    assert judged[8]["reason"] == "意思对"
    no_role = client.post(
        f"/api/scripts/{SCRIPT}/optimize-tasks",
        json={"task_name": "缺类型", "samples": [{"label_id": label_ids[0]}]},
    )
    assert no_role.status_code == 400
    assert "每次必测" in no_role.json()["detail"]
    made_opt = client.post(
        f"/api/scripts/{SCRIPT}/optimize-tasks",
        json={
            "task_name": "第一批优化",
            "description": "接口检查",
            "max_rounds": 2,
            "samples": [
                {"label_id": label_ids[0], "role": "每次必测"},
                {"label_id": label_ids[1], "role": "只测失败"},
            ],
        },
    )
    assert made_opt.status_code == 200, made_opt.text
    assert made_opt.json()["status"] == "排队中"
    assert made_opt.json()["total"] == 2
    assert made_opt.json()["max_rounds"] == 2
    assert made_opt.json()["task_name"] == "第一批优化"
    roles = {item["sample_name"]: item["role"] for item in made_opt.json()["samples"]}
    assert set(roles.values()) == {"每次必测", "只测失败"}
    listed_opt = client.get(f"/api/scripts/{SCRIPT}/optimize-tasks")
    assert listed_opt.status_code == 200
    assert listed_opt.json()["next_number"] == 2
    assert listed_opt.json()["tasks"][0]["id"] == made_opt.json()["id"]
    client.delete(f"/api/scripts/{SCRIPT}")
    assert db.list_test_tasks(SCRIPT)["tasks"] == []
    assert db.list_optimize_tasks(SCRIPT)["tasks"] == []
    gone = client.get(f"/api/scripts/{SCRIPT}/marked-folders")
    assert gone.status_code == 400
    assert not storage._script_dir(SCRIPT).exists()
    print("api ok")


if __name__ == "__main__":
    main()
