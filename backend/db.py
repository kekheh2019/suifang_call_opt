"""话术表。一张表只存注册时的三项：名称、系统指令、话术指令。名称唯一。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

DEFAULT_FOLDER = "默认"
# 一份样例同一时间只能在其中一个目录里。
MARK_STATUSES = ("未测试", "测试未通过", "测试通过", "建议必测", "已归档")
TEST_RESULT_STATUSES = ("未测试", "测试未通过", "测试通过")

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "app.db"


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS script (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                system_instruction TEXT NOT NULL,
                script_instruction TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS marked_folder (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                script_name TEXT NOT NULL,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(script_name, name)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS marked_item (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                folder_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                turns_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT '未测试',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(folder_id, name)
            )
            """
        )
        columns = {row[1] for row in conn.execute("PRAGMA table_info(marked_item)")}
        if "status" not in columns:
            conn.execute("ALTER TABLE marked_item ADD COLUMN status TEXT NOT NULL DEFAULT '未测试'")
        if "patient_name" not in columns:
            conn.execute("ALTER TABLE marked_item ADD COLUMN patient_name TEXT NOT NULL DEFAULT ''")
        if "patient_info" not in columns:
            conn.execute("ALTER TABLE marked_item ADD COLUMN patient_info TEXT NOT NULL DEFAULT ''")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS marked_label (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id INTEGER NOT NULL,
                turn_index INTEGER NOT NULL,
                expected_text TEXT NOT NULL,
                finished INTEGER NOT NULL,
                current_text TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                dialogue_text TEXT NOT NULL DEFAULT '',
                UNIQUE(item_id, turn_index)
            )
            """
        )
        label_columns = {row[1] for row in conn.execute("PRAGMA table_info(marked_label)")}
        if "current_text" not in label_columns:
            conn.execute("ALTER TABLE marked_label ADD COLUMN current_text TEXT NOT NULL DEFAULT ''")
        if "note" not in label_columns:
            conn.execute("ALTER TABLE marked_label ADD COLUMN note TEXT NOT NULL DEFAULT ''")
        if "dialogue_text" not in label_columns:
            conn.execute("ALTER TABLE marked_label ADD COLUMN dialogue_text TEXT NOT NULL DEFAULT ''")
        if "status" not in label_columns:
            conn.execute("ALTER TABLE marked_label ADD COLUMN status TEXT NOT NULL DEFAULT '未测试'")
            # 以前状态记在整条序号上，现在改记到每条样例上。
            conn.execute(
                """
                UPDATE marked_label
                SET status = COALESCE((
                    SELECT item.status FROM marked_item AS item WHERE item.id = marked_label.item_id
                ), '未测试')
                """
            )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS test_task (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                script_name TEXT NOT NULL,
                task_number INTEGER NOT NULL DEFAULT 0,
                task_name TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                total INTEGER NOT NULL,
                tested INTEGER NOT NULL DEFAULT 0,
                judged INTEGER NOT NULL DEFAULT 0,
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        task_columns = {row[1] for row in conn.execute("PRAGMA table_info(test_task)")}
        if "task_number" not in task_columns:
            conn.execute("ALTER TABLE test_task ADD COLUMN task_number INTEGER NOT NULL DEFAULT 0")
        if "task_name" not in task_columns:
            conn.execute("ALTER TABLE test_task ADD COLUMN task_name TEXT NOT NULL DEFAULT ''")
        if "description" not in task_columns:
            conn.execute("ALTER TABLE test_task ADD COLUMN description TEXT NOT NULL DEFAULT ''")
        scripts = conn.execute(
            "SELECT DISTINCT script_name FROM test_task WHERE task_number = 0"
        ).fetchall()
        for script in scripts:
            biggest = conn.execute(
                "SELECT MAX(task_number) AS biggest FROM test_task WHERE script_name = ?",
                (script["script_name"],),
            ).fetchone()["biggest"]
            next_number = int(biggest or 0) + 1
            zeros = conn.execute(
                """
                SELECT id FROM test_task
                WHERE script_name = ? AND task_number = 0
                ORDER BY id
                """,
                (script["script_name"],),
            ).fetchall()
            for row in zeros:
                conn.execute(
                    "UPDATE test_task SET task_number = ? WHERE id = ?",
                    (next_number, row["id"]),
                )
                next_number += 1
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS test_task_sample (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                label_id INTEGER NOT NULL,
                folder_name TEXT NOT NULL,
                item_name TEXT NOT NULL,
                sample_name TEXT NOT NULL,
                dialogue_text TEXT NOT NULL,
                expected_text TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                current_text TEXT NOT NULL DEFAULT '',
                origin_status TEXT NOT NULL DEFAULT '未测试',
                status TEXT NOT NULL,
                reply_text TEXT NOT NULL DEFAULT '',
                seconds REAL,
                reason TEXT NOT NULL DEFAULT '',
                sort_order INTEGER NOT NULL
            )
            """
        )
        sample_columns = {row[1] for row in conn.execute("PRAGMA table_info(test_task_sample)")}
        if "current_text" not in sample_columns:
            conn.execute("ALTER TABLE test_task_sample ADD COLUMN current_text TEXT NOT NULL DEFAULT ''")
        if "patient_name" not in sample_columns:
            conn.execute("ALTER TABLE test_task_sample ADD COLUMN patient_name TEXT NOT NULL DEFAULT ''")
        if "patient_info" not in sample_columns:
            conn.execute("ALTER TABLE test_task_sample ADD COLUMN patient_info TEXT NOT NULL DEFAULT ''")
            conn.execute(
                """
                UPDATE test_task_sample
                SET current_text = COALESCE((
                    SELECT label.current_text
                    FROM marked_label AS label
                    WHERE label.id = test_task_sample.label_id
                ), '')
                WHERE current_text = ''
                """
            )
        if "origin_status" not in sample_columns:
            conn.execute("ALTER TABLE test_task_sample ADD COLUMN origin_status TEXT NOT NULL DEFAULT '未测试'")
            conn.execute(
                """
                UPDATE test_task_sample
                SET origin_status = COALESCE((
                    SELECT COALESCE(label.status, item.status, '未测试')
                    FROM marked_label AS label
                    JOIN marked_item AS item ON item.id = label.item_id
                    WHERE label.id = test_task_sample.label_id
                ), '未测试')
                """
            )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS optimize_task (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                script_name TEXT NOT NULL,
                task_number INTEGER NOT NULL DEFAULT 0,
                task_name TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                max_rounds INTEGER NOT NULL DEFAULT 3,
                status TEXT NOT NULL,
                optimize_count INTEGER NOT NULL DEFAULT 0,
                stop_reason TEXT NOT NULL DEFAULT '',
                original_prompt TEXT NOT NULL DEFAULT '',
                final_prompt TEXT NOT NULL DEFAULT '',
                notes_json TEXT NOT NULL DEFAULT '[]',
                changes_json TEXT NOT NULL DEFAULT '[]',
                experience TEXT NOT NULL DEFAULT '',
                save_experience INTEGER NOT NULL DEFAULT 0,
                applied INTEGER NOT NULL DEFAULT 0,
                total INTEGER NOT NULL DEFAULT 0,
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        opt_task_columns = {row[1] for row in conn.execute("PRAGMA table_info(optimize_task)")}
        if "trace_json" not in opt_task_columns:
            conn.execute("ALTER TABLE optimize_task ADD COLUMN trace_json TEXT NOT NULL DEFAULT '[]'")
        if "guidance_text" not in opt_task_columns:
            conn.execute("ALTER TABLE optimize_task ADD COLUMN guidance_text TEXT NOT NULL DEFAULT ''")
        if "directions_json" not in opt_task_columns:
            conn.execute("ALTER TABLE optimize_task ADD COLUMN directions_json TEXT NOT NULL DEFAULT '[]'")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sediment_item (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope TEXT NOT NULL,
                script_name TEXT NOT NULL DEFAULT '',
                text TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS optimize_task_sample (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                label_id INTEGER NOT NULL,
                folder_name TEXT NOT NULL,
                item_name TEXT NOT NULL,
                sample_name TEXT NOT NULL,
                dialogue_text TEXT NOT NULL,
                expected_text TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                current_text TEXT NOT NULL DEFAULT '',
                origin_status TEXT NOT NULL DEFAULT '未测试',
                role TEXT NOT NULL,
                latest_status TEXT NOT NULL DEFAULT '等待',
                latest_reply TEXT NOT NULL DEFAULT '',
                latest_reason TEXT NOT NULL DEFAULT '',
                latest_seconds REAL,
                latest_passed INTEGER,
                sort_order INTEGER NOT NULL
            )
            """
        )
        opt_sample_columns = {row[1] for row in conn.execute("PRAGMA table_info(optimize_task_sample)")}
        if "patient_name" not in opt_sample_columns:
            conn.execute("ALTER TABLE optimize_task_sample ADD COLUMN patient_name TEXT NOT NULL DEFAULT ''")
        if "patient_info" not in opt_sample_columns:
            conn.execute("ALTER TABLE optimize_task_sample ADD COLUMN patient_info TEXT NOT NULL DEFAULT ''")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS optimize_round (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                round_index INTEGER NOT NULL,
                prompt_used TEXT NOT NULL DEFAULT '',
                optimize_count_after INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS optimize_round_result (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round_id INTEGER NOT NULL,
                sample_id INTEGER NOT NULL,
                passed INTEGER NOT NULL,
                reply_text TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL DEFAULT '',
                seconds REAL,
                status TEXT NOT NULL DEFAULT ''
            )
            """
        )


def insert_script(name: str, system_instruction: str, script_instruction: str, now: str) -> dict:
    init_db()
    try:
        with connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO script (name, system_instruction, script_instruction, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (name, system_instruction, script_instruction, now, now),
            )
            script_id = cursor.lastrowid
    except sqlite3.IntegrityError as exc:
        raise ValueError("这个名称已经有了") from exc
    return get_script_row(name) or {"id": script_id, "name": name}


def get_script_row(name: str) -> dict | None:
    init_db()
    with connect() as conn:
        row = conn.execute("SELECT * FROM script WHERE name = ?", (name,)).fetchone()
    return dict(row) if row else None


def list_script_rows() -> list[dict]:
    init_db()
    with connect() as conn:
        rows = conn.execute("SELECT * FROM script ORDER BY updated_at DESC, id DESC").fetchall()
    return [dict(row) for row in rows]


def update_script_row(old_name: str, new_name: str, system_instruction: str, script_instruction: str, now: str) -> None:
    init_db()
    try:
        with connect() as conn:
            conn.execute(
                """
                UPDATE script
                SET name = ?, system_instruction = ?, script_instruction = ?, updated_at = ?
                WHERE name = ?
                """,
                (new_name, system_instruction, script_instruction, now, old_name),
            )
            if old_name != new_name:
                conn.execute(
                    "UPDATE marked_folder SET script_name = ? WHERE script_name = ?",
                    (new_name, old_name),
                )
                conn.execute(
                    "UPDATE test_task SET script_name = ? WHERE script_name = ?",
                    (new_name, old_name),
                )
                conn.execute(
                    "UPDATE optimize_task SET script_name = ? WHERE script_name = ?",
                    (new_name, old_name),
                )
    except sqlite3.IntegrityError as exc:
        raise ValueError("这个名称已经有了") from exc


def delete_script_row(name: str) -> None:
    init_db()
    with connect() as conn:
        _delete_marked_script(conn, name)
        _delete_test_tasks(conn, name)
        _delete_optimize_tasks(conn, name)
        conn.execute("DELETE FROM script WHERE name = ?", (name,))


def _delete_test_tasks(conn: sqlite3.Connection, script_name: str) -> None:
    tasks = conn.execute("SELECT id FROM test_task WHERE script_name = ?", (script_name,)).fetchall()
    for task in tasks:
        conn.execute("DELETE FROM test_task_sample WHERE task_id = ?", (task["id"],))
    conn.execute("DELETE FROM test_task WHERE script_name = ?", (script_name,))


def _delete_optimize_tasks(conn: sqlite3.Connection, script_name: str) -> None:
    tasks = conn.execute("SELECT id FROM optimize_task WHERE script_name = ?", (script_name,)).fetchall()
    for task in tasks:
        rounds = conn.execute(
            "SELECT id FROM optimize_round WHERE task_id = ?",
            (task["id"],),
        ).fetchall()
        for round_row in rounds:
            conn.execute("DELETE FROM optimize_round_result WHERE round_id = ?", (round_row["id"],))
        conn.execute("DELETE FROM optimize_round WHERE task_id = ?", (task["id"],))
        conn.execute("DELETE FROM optimize_task_sample WHERE task_id = ?", (task["id"],))
    conn.execute("DELETE FROM optimize_task WHERE script_name = ?", (script_name,))


def _delete_marked_script(conn: sqlite3.Connection, script_name: str) -> None:
    """删掉这套话术下面的标记文件夹、标记和打标。"""
    folders = conn.execute(
        "SELECT id FROM marked_folder WHERE script_name = ?",
        (script_name,),
    ).fetchall()
    for folder in folders:
        _delete_folder_rows(conn, folder["id"])


def _delete_folder_rows(conn: sqlite3.Connection, folder_id: int) -> None:
    items = conn.execute("SELECT id FROM marked_item WHERE folder_id = ?", (folder_id,)).fetchall()
    for item in items:
        conn.execute("DELETE FROM marked_label WHERE item_id = ?", (item["id"],))
    conn.execute("DELETE FROM marked_item WHERE folder_id = ?", (folder_id,))
    conn.execute("DELETE FROM marked_folder WHERE id = ?", (folder_id,))


def list_marked_folders(script_name: str) -> list[dict]:
    """每条话术都有一个「默认」文件夹，没有就补上。默认排在最前面。"""
    init_db()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO marked_folder (script_name, name, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (script_name, DEFAULT_FOLDER, now, now),
        )
        rows = conn.execute(
            """
            SELECT id, name, created_at, updated_at
            FROM marked_folder
            WHERE script_name = ?
            ORDER BY CASE WHEN name = ? THEN 0 ELSE 1 END, updated_at DESC, id DESC
            """,
            (script_name, DEFAULT_FOLDER),
        ).fetchall()
    return [dict(row) for row in rows]


def create_marked_folder(script_name: str, name: str, now: str) -> dict:
    init_db()
    try:
        with connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO marked_folder (script_name, name, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (script_name, name, now, now),
            )
            folder_id = cursor.lastrowid
    except sqlite3.IntegrityError as exc:
        raise ValueError("这个名称已经有了") from exc
    return {"id": folder_id, "name": name, "created_at": now, "updated_at": now}


def delete_marked_folder(script_name: str, name: str) -> None:
    if name == DEFAULT_FOLDER:
        raise ValueError("默认文件夹不能删除")
    init_db()
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM marked_folder WHERE script_name = ? AND name = ?",
            (script_name, name),
        ).fetchone()
        if row is None:
            raise ValueError("没有找到这个文件夹")
        _delete_folder_rows(conn, row["id"])


def _dialogue_lines(turns: list[dict], end: int) -> str:
    lines = []
    for turn in turns[:end]:
        who = "AI" if turn.get("role") == "ai" else "患者"
        lines.append(f"{who}：{turn.get('text') or ''}")
    return "\n".join(lines)


def sample_dialogue(turns: list[dict], turn_index: int) -> str:
    """标在 AI 上时，对话内容是这句之前的内容。标在结尾的患者上时，患者这句也算进对话。"""
    if turn_index < 0 or turn_index >= len(turns):
        return ""
    end = turn_index if turns[turn_index].get("role") == "ai" else turn_index + 1
    return _dialogue_lines(turns, end)


def list_marked_items(script_name: str, folder_name: str, status: str) -> dict:
    if status not in MARK_STATUSES:
        raise ValueError("没有这个分类")
    init_db()
    with connect() as conn:
        folder = _folder_row(conn, script_name, folder_name)
        counted = conn.execute(
            """
            SELECT label.status AS status, COUNT(label.id) AS total
            FROM marked_item AS item
            JOIN marked_label AS label ON label.item_id = item.id
            WHERE item.folder_id = ?
            GROUP BY label.status
            """,
            (folder["id"],),
        ).fetchall()
        counts = {name: 0 for name in MARK_STATUSES}
        for row in counted:
            if row["status"] in counts:
                counts[row["status"]] = row["total"]
        names = conn.execute(
            "SELECT name FROM marked_item WHERE folder_id = ?",
            (folder["id"],),
        ).fetchall()
        # 先取这个文件夹下全部样例，用来固定 1-1、1-2 的名称，再按目录筛。
        sample_rows = conn.execute(
            """
            SELECT item.name AS item_name, item.turns_json, item.updated_at,
                   item.patient_name, item.patient_info,
                   label.id AS label_id, label.turn_index, label.expected_text,
                   label.current_text, label.note, label.dialogue_text, label.status AS label_status
            FROM marked_item AS item
            JOIN marked_label AS label ON label.item_id = item.id
            WHERE item.folder_id = ?
            ORDER BY item.id, label.turn_index, label.id
            """,
            (folder["id"],),
        ).fetchall()
    numbers = [int(row["name"]) for row in names if str(row["name"]).isdigit()]
    next_number = (max(numbers) if numbers else 0) + 1
    grouped: dict[str, list] = {}
    for row in sample_rows:
        grouped.setdefault(row["item_name"], []).append(row)
    ordered_names = sorted(grouped, key=lambda name: (0, int(name)) if str(name).isdigit() else (1, name))
    samples = []
    items_seen: dict[str, dict] = {}
    for item_name in ordered_names:
        group = grouped[item_name]
        turns = json.loads(group[0]["turns_json"] or "[]")
        for index, row in enumerate(group, start=1):
            label_status = row["label_status"] if row["label_status"] in MARK_STATUSES else "未测试"
            if label_status != status:
                continue
            turn_index = row["turn_index"]
            dialogue = row["dialogue_text"] or sample_dialogue(turns, turn_index)
            current = row["current_text"] or ""
            if not current and 0 <= turn_index < len(turns) and turns[turn_index].get("role") == "ai":
                current = turns[turn_index].get("text") or ""
            samples.append({
                "id": row["label_id"],
                "item_name": item_name,
                "sample_name": f"{item_name}-{index}",
                "status": label_status,
                "dialogue": dialogue,
                "current_text": current,
                "expected_text": row["expected_text"],
                "note": row["note"] or "",
                "patient_name": row["patient_name"] or "",
                "patient_info": row["patient_info"] or "",
                "updated_at": row["updated_at"],
            })
            items_seen[item_name] = {
                "name": item_name,
                "status": label_status,
                "updated_at": row["updated_at"],
            }
    return {
        "status": status,
        "counts": counts,
        "items": list(items_seen.values()),
        "samples": samples,
        "next_number": next_number,
    }


def create_marked_item(
    script_name: str,
    folder_name: str,
    name: str,
    turns: list[dict],
    marks: list[dict],
    now: str,
    patient_name: str = "",
    patient_info: str = "",
) -> dict:
    init_db()
    try:
        with connect() as conn:
            folder = _folder_row(conn, script_name, folder_name)
            cursor = conn.execute(
                """
                INSERT INTO marked_item (
                    folder_id, name, turns_json, status, created_at, updated_at,
                    patient_name, patient_info
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    folder["id"],
                    name,
                    json.dumps(turns, ensure_ascii=False),
                    "未测试",
                    now,
                    now,
                    (patient_name or "").strip(),
                    (patient_info or "").strip(),
                ),
            )
            item_id = cursor.lastrowid
            conn.executemany(
                """
                INSERT INTO marked_label
                    (item_id, turn_index, expected_text, finished, current_text, note, dialogue_text, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, '未测试')
                """,
                [
                    (
                        item_id,
                        mark["turn_index"],
                        mark["expected_text"],
                        1 if mark["finished"] else 0,
                        mark.get("current_text") or "",
                        mark.get("note") or "",
                        sample_dialogue(turns, mark["turn_index"]),
                    )
                    for mark in marks
                ],
            )
            conn.execute("UPDATE marked_folder SET updated_at = ? WHERE id = ?", (now, folder["id"]))
    except sqlite3.IntegrityError as exc:
        raise ValueError("这个名称已经有了") from exc
    return {
        "id": item_id,
        "name": name,
        "status": "未测试",
        "mark_count": len(marks),
        "patient_name": (patient_name or "").strip(),
        "patient_info": (patient_info or "").strip(),
        "created_at": now,
        "updated_at": now,
    }


def update_marked_sample(
    script_name: str,
    folder_name: str,
    item_name: str,
    label_id: int,
    current_text: str,
    expected_text: str,
    note: str,
    now: str,
    patient_name: str | None = None,
    patient_info: str | None = None,
) -> dict:
    """改一条样例的现有回复、正确回复、备注，以及同序号的患者信息。正确回复不能空。"""
    expected = (expected_text or "").strip()
    if not expected:
        raise ValueError("正确回复不能为空")
    init_db()
    with connect() as conn:
        folder = _folder_row(conn, script_name, folder_name)
        item = conn.execute(
            "SELECT id, patient_name, patient_info FROM marked_item WHERE folder_id = ? AND name = ?",
            (folder["id"], item_name),
        ).fetchone()
        if item is None:
            raise ValueError("没有找到这条标记")
        updated = conn.execute(
            """
            UPDATE marked_label
            SET current_text = ?, expected_text = ?, note = ?
            WHERE id = ? AND item_id = ?
            """,
            ((current_text or "").strip(), expected, (note or "").strip(), label_id, item["id"]),
        ).rowcount
        if not updated:
            raise ValueError("没有找到这条样例")
        next_name = item["patient_name"] or ""
        next_info = item["patient_info"] or ""
        if patient_name is not None:
            next_name = str(patient_name or "").strip()
        if patient_info is not None:
            next_info = str(patient_info or "").strip()
        conn.execute(
            """
            UPDATE marked_item
            SET updated_at = ?, patient_name = ?, patient_info = ?
            WHERE id = ?
            """,
            (now, next_name, next_info, item["id"]),
        )
    return {
        "id": label_id,
        "current_text": (current_text or "").strip(),
        "expected_text": expected,
        "note": (note or "").strip(),
        "patient_name": next_name,
        "patient_info": next_info,
        "updated_at": now,
    }


def set_marked_sample_status(
    script_name: str,
    folder_name: str,
    item_name: str,
    label_id: int,
    status: str,
    now: str,
) -> dict:
    """把样例挪到另一个目录。五个目录互斥。"""
    target = (status or "").strip()
    if target not in MARK_STATUSES:
        raise ValueError("没有这个分类")
    init_db()
    with connect() as conn:
        folder = _folder_row(conn, script_name, folder_name)
        item = conn.execute(
            "SELECT id FROM marked_item WHERE folder_id = ? AND name = ?",
            (folder["id"], item_name),
        ).fetchone()
        if item is None:
            raise ValueError("没有找到这条标记")
        updated = conn.execute(
            "UPDATE marked_label SET status = ? WHERE id = ? AND item_id = ?",
            (target, label_id, item["id"]),
        ).rowcount
        if not updated:
            raise ValueError("没有找到这条样例")
        conn.execute("UPDATE marked_item SET updated_at = ? WHERE id = ?", (now, item["id"]))
    return {"id": label_id, "status": target, "updated_at": now}


def apply_test_result_to_label(label_id: int, passed: bool, now: str) -> None:
    """未测试的样例，测完后进测试通过或测试未通过。其它目录不动。"""
    target = "测试通过" if passed else "测试未通过"
    init_db()
    with connect() as conn:
        row = conn.execute("SELECT id, item_id, status FROM marked_label WHERE id = ?", (label_id,)).fetchone()
        if row is None:
            return
        if row["status"] != "未测试":
            return
        conn.execute("UPDATE marked_label SET status = ? WHERE id = ?", (target, label_id))
        conn.execute("UPDATE marked_item SET updated_at = ? WHERE id = ?", (now, row["item_id"]))


def delete_marked_sample(script_name: str, folder_name: str, item_name: str, label_id: int) -> None:
    """删掉一条样例。这个序号下没有样例了，就把整条序号一起删掉。"""
    init_db()
    with connect() as conn:
        folder = _folder_row(conn, script_name, folder_name)
        item = conn.execute(
            "SELECT id FROM marked_item WHERE folder_id = ? AND name = ?",
            (folder["id"], item_name),
        ).fetchone()
        if item is None:
            raise ValueError("没有找到这条标记")
        removed = conn.execute(
            "DELETE FROM marked_label WHERE id = ? AND item_id = ?",
            (label_id, item["id"]),
        ).rowcount
        if not removed:
            raise ValueError("没有找到这条样例")
        left = conn.execute(
            "SELECT COUNT(*) AS total FROM marked_label WHERE item_id = ?",
            (item["id"],),
        ).fetchone()["total"]
        if not left:
            conn.execute("DELETE FROM marked_item WHERE id = ?", (item["id"],))


def delete_marked_item(script_name: str, folder_name: str, item_name: str) -> None:
    init_db()
    with connect() as conn:
        folder = _folder_row(conn, script_name, folder_name)
        row = conn.execute(
            "SELECT id FROM marked_item WHERE folder_id = ? AND name = ?",
            (folder["id"], item_name),
        ).fetchone()
        if row is None:
            raise ValueError("没有找到这条标记")
        conn.execute("DELETE FROM marked_label WHERE item_id = ?", (row["id"],))
        conn.execute("DELETE FROM marked_item WHERE id = ?", (row["id"],))


def _folder_row(conn: sqlite3.Connection, script_name: str, folder_name: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT id FROM marked_folder WHERE script_name = ? AND name = ?",
        (script_name, folder_name),
    ).fetchone()
    if row is None:
        raise ValueError("没有找到这个文件夹")
    return row


def list_script_samples(script_name: str) -> list[dict]:
    """这条话术下所有文件夹里的样例，用来勾选测试任务。"""
    init_db()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT folder.name AS folder_name, item.id AS item_id, item.name AS item_name,
                   item.turns_json, item.patient_name, item.patient_info,
                   label.id AS label_id, label.turn_index, label.expected_text,
                   label.current_text, label.note, label.dialogue_text, label.status AS label_status
            FROM marked_folder AS folder
            JOIN marked_item AS item ON item.folder_id = folder.id
            JOIN marked_label AS label ON label.item_id = item.id
            WHERE folder.script_name = ?
            ORDER BY CASE WHEN folder.name = ? THEN 0 ELSE 1 END,
                     folder.id, item.id, label.turn_index, label.id
            """,
            (script_name, DEFAULT_FOLDER),
        ).fetchall()
    grouped: dict[int, list] = {}
    for row in rows:
        grouped.setdefault(row["item_id"], []).append(row)
    samples = []
    for group in grouped.values():
        turns = json.loads(group[0]["turns_json"] or "[]")
        for index, row in enumerate(group, start=1):
            turn_index = row["turn_index"]
            dialogue = row["dialogue_text"] or sample_dialogue(turns, turn_index)
            current = row["current_text"] or ""
            if not current and 0 <= turn_index < len(turns) and turns[turn_index].get("role") == "ai":
                current = turns[turn_index].get("text") or ""
            label_status = row["label_status"] if row["label_status"] in MARK_STATUSES else "未测试"
            samples.append({
                "id": row["label_id"],
                "folder_name": row["folder_name"],
                "item_name": row["item_name"],
                "sample_name": f"{row['item_name']}-{index}",
                "item_status": label_status,
                "dialogue": dialogue,
                "current_text": current,
                "expected_text": row["expected_text"],
                "note": row["note"] or "",
                "patient_name": row["patient_name"] or "",
                "patient_info": row["patient_info"] or "",
            })
    return samples


def next_test_task_number(script_name: str) -> int:
    init_db()
    with connect() as conn:
        row = conn.execute(
            "SELECT MAX(task_number) AS biggest FROM test_task WHERE script_name = ?",
            (script_name,),
        ).fetchone()
    biggest = row["biggest"] if row and row["biggest"] is not None else 0
    return int(biggest) + 1


def interrupt_running_tasks(now: str) -> None:
    """服务重新启动时，把没跑完的测试任务和优化任务标成已中断。"""
    init_db()
    with connect() as conn:
        conn.execute(
            """
            UPDATE test_task
            SET status = '已中断', error = '服务重启了，这次测试停在这里', updated_at = ?
            WHERE status IN ('排队中', '测试中', '评价中')
            """,
            (now,),
        )
        conn.execute(
            """
            UPDATE optimize_task
            SET status = '已中断', error = '服务重启了，这次优化停在这里', updated_at = ?
            WHERE status IN ('排队中', '测试中', '评价中', '改写中')
            """,
            (now,),
        )


def create_test_task(
    script_name: str,
    task_name: str,
    description: str,
    label_ids: list,
    now: str,
) -> dict:
    """按勾选顺序记下最多 50 条样例。内容当时抄一份，之后改样例不影响这次记录。"""
    name = (task_name or "").strip()
    if not name:
        raise ValueError("请填写测试名称")
    note = (description or "").strip()
    ids: list[int] = []
    for raw in label_ids or []:
        try:
            number = int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("样例选得不对") from exc
        if number not in ids:
            ids.append(number)
    if not ids:
        raise ValueError("请至少选择一条样例")
    if len(ids) > 50:
        raise ValueError("一次最多选择 50 条样例")
    init_db()
    with connect() as conn:
        marks = ",".join("?" for _ in ids)
        found = conn.execute(
            f"""
            SELECT label.id AS label_id, folder.name AS folder_name, item.id AS item_id,
                   item.name AS item_name, item.turns_json, item.patient_name, item.patient_info,
                   label.status AS label_status,
                   label.turn_index, label.expected_text, label.current_text,
                   label.note, label.dialogue_text
            FROM marked_label AS label
            JOIN marked_item AS item ON item.id = label.item_id
            JOIN marked_folder AS folder ON folder.id = item.folder_id
            WHERE folder.script_name = ? AND label.id IN ({marks})
            """,
            (script_name, *ids),
        ).fetchall()
        by_id = {row["label_id"]: row for row in found}
        if len(by_id) != len(ids):
            raise ValueError("没有找到这些样例")
        item_ids = sorted({row["item_id"] for row in found})
        item_marks = ",".join("?" for _ in item_ids)
        siblings = conn.execute(
            f"""
            SELECT id, item_id FROM marked_label
            WHERE item_id IN ({item_marks})
            ORDER BY item_id, turn_index, id
            """,
            item_ids,
        ).fetchall()
        sample_names: dict[int, str] = {}
        current_item = None
        order = 0
        item_names = {row["item_id"]: row["item_name"] for row in found}
        for sibling in siblings:
            if sibling["item_id"] != current_item:
                current_item = sibling["item_id"]
                order = 1
            else:
                order += 1
            sample_names[sibling["id"]] = f"{item_names.get(sibling['item_id'], '')}-{order}"
        biggest = conn.execute(
            "SELECT MAX(task_number) AS biggest FROM test_task WHERE script_name = ?",
            (script_name,),
        ).fetchone()["biggest"]
        task_number = int(biggest or 0) + 1
        cursor = conn.execute(
            """
            INSERT INTO test_task (
                script_name, task_number, task_name, description,
                status, total, tested, judged, error, created_at, updated_at
            ) VALUES (?, ?, ?, ?, '排队中', ?, 0, 0, '', ?, ?)
            """,
            (script_name, task_number, name, note, len(ids), now, now),
        )
        task_id = cursor.lastrowid
        for index, label_id in enumerate(ids):
            row = by_id[label_id]
            turns = json.loads(row["turns_json"] or "[]")
            turn_index = row["turn_index"]
            dialogue = row["dialogue_text"] or sample_dialogue(turns, turn_index)
            current = row["current_text"] or ""
            if not current and 0 <= turn_index < len(turns) and turns[turn_index].get("role") == "ai":
                current = turns[turn_index].get("text") or ""
            origin = row["label_status"] if row["label_status"] in MARK_STATUSES else "未测试"
            conn.execute(
                """
                INSERT INTO test_task_sample (
                    task_id, label_id, folder_name, item_name, sample_name, dialogue_text,
                    expected_text, note, current_text, origin_status,
                    status, reply_text, seconds, reason, sort_order,
                    patient_name, patient_info
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '等待', '', NULL, '', ?, ?, ?)
                """,
                (
                    task_id,
                    label_id,
                    row["folder_name"],
                    row["item_name"],
                    sample_names.get(label_id) or f"{row['item_name']}-1",
                    dialogue,
                    row["expected_text"],
                    row["note"] or "",
                    current,
                    origin,
                    index,
                    row["patient_name"] or "",
                    row["patient_info"] or "",
                ),
            )
    return get_test_task(script_name, task_id)


def list_test_tasks(script_name: str) -> dict:
    init_db()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT task.*,
                   SUM(CASE WHEN sample.status = '通过' THEN 1 ELSE 0 END) AS passed,
                   SUM(CASE WHEN sample.status IN ('未通过', '测试失败') THEN 1 ELSE 0 END) AS failed
            FROM test_task AS task
            LEFT JOIN test_task_sample AS sample ON sample.task_id = task.id
            WHERE task.script_name = ?
            GROUP BY task.id
            ORDER BY task.task_number DESC, task.id DESC
            """,
            (script_name,),
        ).fetchall()
        biggest = conn.execute(
            "SELECT MAX(task_number) AS biggest FROM test_task WHERE script_name = ?",
            (script_name,),
        ).fetchone()["biggest"]
    return {
        "tasks": [_task_dict(row) for row in rows],
        "next_number": int(biggest or 0) + 1,
    }


def get_test_task(script_name: str, task_id: int) -> dict:
    init_db()
    with connect() as conn:
        task = conn.execute(
            "SELECT * FROM test_task WHERE id = ? AND script_name = ?",
            (task_id, script_name),
        ).fetchone()
        if task is None:
            raise ValueError("没有找到这次测试")
        samples = conn.execute(
            "SELECT * FROM test_task_sample WHERE task_id = ? ORDER BY sort_order, id",
            (task_id,),
        ).fetchall()
        counts = conn.execute(
            """
            SELECT SUM(CASE WHEN status = '通过' THEN 1 ELSE 0 END) AS passed,
                   SUM(CASE WHEN status IN ('未通过', '测试失败') THEN 1 ELSE 0 END) AS failed
            FROM test_task_sample WHERE task_id = ?
            """,
            (task_id,),
        ).fetchone()
    data = _task_dict(task, counts)
    data["samples"] = [
        {
            "id": row["id"],
            "folder_name": row["folder_name"],
            "item_name": row["item_name"],
            "sample_name": row["sample_name"],
            "dialogue": row["dialogue_text"],
            "expected_text": row["expected_text"],
            "note": row["note"] or "",
            "current_text": row["current_text"] if "current_text" in row.keys() else "",
            "patient_name": row["patient_name"] if "patient_name" in row.keys() else "",
            "patient_info": row["patient_info"] if "patient_info" in row.keys() else "",
            "origin_status": (
                row["origin_status"]
                if "origin_status" in row.keys() and row["origin_status"] in MARK_STATUSES
                else "未测试"
            ),
            "status": row["status"],
            "reply_text": row["reply_text"] or "",
            "seconds": row["seconds"],
            "reason": row["reason"] or "",
        }
        for row in samples
    ]
    return data


def task_samples_waiting(task_id: int) -> list[dict]:
    """取出还没测完的样例。只给后台跑任务用。"""
    init_db()
    with connect() as conn:
        task = conn.execute("SELECT * FROM test_task WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            return []
        rows = conn.execute(
            """
            SELECT id, label_id, dialogue_text, expected_text, note, sample_name, status,
                   patient_name, patient_info
            FROM test_task_sample
            WHERE task_id = ? AND status = '等待'
            ORDER BY sort_order, id
            """,
            (task_id,),
        ).fetchall()
    return [{"script_name": task["script_name"], "task_status": task["status"], **dict(row)} for row in rows]


def save_task_sample(
    task_id: int,
    sample_id: int,
    now: str,
    task_status: str,
    sample_status: str,
    reply_text: str = "",
    seconds: float | None = None,
    reason: str = "",
    error: str | None = None,
) -> None:
    """记下一条样例的进度，并刷新整次任务测了几条、评了几条。"""
    init_db()
    with connect() as conn:
        if seconds is None:
            conn.execute(
                """
                UPDATE test_task_sample
                SET status = ?, reply_text = ?, reason = ?
                WHERE id = ? AND task_id = ?
                """,
                (sample_status, reply_text or "", reason or "", sample_id, task_id),
            )
        else:
            conn.execute(
                """
                UPDATE test_task_sample
                SET status = ?, reply_text = ?, seconds = ?, reason = ?
                WHERE id = ? AND task_id = ?
                """,
                (sample_status, reply_text or "", seconds, reason or "", sample_id, task_id),
            )
        _refresh_task_counts(conn, task_id, task_status, now, error)


def mark_task(task_id: int, status: str, now: str, error: str | None = None) -> None:
    init_db()
    with connect() as conn:
        _refresh_task_counts(conn, task_id, status, now, error)


def _refresh_task_counts(conn: sqlite3.Connection, task_id: int, status: str, now: str, error: str | None) -> None:
    counts = conn.execute(
        """
        SELECT SUM(CASE WHEN status NOT IN ('等待', '测试中') THEN 1 ELSE 0 END) AS tested,
               SUM(CASE WHEN status IN ('通过', '未通过', '测试失败') THEN 1 ELSE 0 END) AS judged
        FROM test_task_sample WHERE task_id = ?
        """,
        (task_id,),
    ).fetchone()
    tested = counts["tested"] or 0
    judged = counts["judged"] or 0
    if error is None:
        conn.execute(
            """
            UPDATE test_task
            SET status = ?, tested = ?, judged = ?, updated_at = ?
            WHERE id = ?
            """,
            (status, tested, judged, now, task_id),
        )
    else:
        conn.execute(
            """
            UPDATE test_task
            SET status = ?, tested = ?, judged = ?, updated_at = ?, error = ?
            WHERE id = ?
            """,
            (status, tested, judged, now, error, task_id),
        )


def _task_dict(row: sqlite3.Row, counts: sqlite3.Row | None = None) -> dict:
    keys = row.keys()
    passed = counts["passed"] if counts is not None else row["passed"] if "passed" in keys else 0
    failed = counts["failed"] if counts is not None else row["failed"] if "failed" in keys else 0
    return {
        "id": row["id"],
        "task_number": row["task_number"] if "task_number" in keys else 0,
        "task_name": row["task_name"] if "task_name" in keys else "",
        "description": row["description"] if "description" in keys else "",
        "status": row["status"],
        "total": row["total"],
        "tested": row["tested"] or 0,
        "judged": row["judged"] or 0,
        "passed": passed or 0,
        "failed": failed or 0,
        "error": row["error"] or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def upsert_from_file(name: str, system_instruction: str, script_instruction: str, updated_at: str) -> None:
    """把以前写在文件夹里的话术补进表，已有同名记录不覆盖。"""
    init_db()
    with connect() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO script
                (name, system_instruction, script_instruction, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (name, system_instruction, script_instruction, updated_at, updated_at),
        )


OPTIMIZE_ROLES = ("每次必测", "只测失败")


def create_optimize_task(
    script_name: str,
    task_name: str,
    description: str,
    max_rounds: int,
    samples: list,
    original_prompt: str,
    now: str,
    guidance_text: str = "",
) -> dict:
    """按勾选样例建优化任务。每条必须标明每次必测或只测失败。"""
    name = (task_name or "").strip()
    if not name:
        raise ValueError("请填写优化名称")
    note = (description or "").strip()
    guide = (guidance_text or "").strip()
    try:
        rounds = int(max_rounds)
    except (TypeError, ValueError) as exc:
        raise ValueError("最多优化次数要填数字") from exc
    rounds = min(max(rounds, 1), 10)
    items: list[dict] = []
    seen: set[int] = set()
    for raw in samples or []:
        if not isinstance(raw, dict):
            raise ValueError("样例选得不对")
        try:
            label_id = int(raw.get("label_id"))
        except (TypeError, ValueError) as exc:
            raise ValueError("样例选得不对") from exc
        role = str(raw.get("role") or "").strip()
        if role not in OPTIMIZE_ROLES:
            raise ValueError("每条样例都要选「每次必测」或「只测失败」")
        if label_id in seen:
            continue
        seen.add(label_id)
        items.append({"label_id": label_id, "role": role})
    if not items:
        raise ValueError("请至少选择一条样例")
    if len(items) > 50:
        raise ValueError("一次最多选择 50 条样例")
    ids = [item["label_id"] for item in items]
    init_db()
    with connect() as conn:
        marks = ",".join("?" for _ in ids)
        found = conn.execute(
            f"""
            SELECT label.id AS label_id, folder.name AS folder_name, item.id AS item_id,
                   item.name AS item_name, item.turns_json, item.patient_name, item.patient_info,
                   label.status AS label_status,
                   label.turn_index, label.expected_text, label.current_text,
                   label.note, label.dialogue_text
            FROM marked_label AS label
            JOIN marked_item AS item ON item.id = label.item_id
            JOIN marked_folder AS folder ON folder.id = item.folder_id
            WHERE folder.script_name = ? AND label.id IN ({marks})
            """,
            (script_name, *ids),
        ).fetchall()
        by_id = {row["label_id"]: row for row in found}
        if len(by_id) != len(ids):
            raise ValueError("没有找到这些样例")
        item_ids = sorted({row["item_id"] for row in found})
        item_marks = ",".join("?" for _ in item_ids)
        siblings = conn.execute(
            f"""
            SELECT id, item_id FROM marked_label
            WHERE item_id IN ({item_marks})
            ORDER BY item_id, turn_index, id
            """,
            item_ids,
        ).fetchall()
        sample_names: dict[int, str] = {}
        current_item = None
        order = 0
        item_names = {row["item_id"]: row["item_name"] for row in found}
        for sibling in siblings:
            if sibling["item_id"] != current_item:
                current_item = sibling["item_id"]
                order = 1
            else:
                order += 1
            sample_names[sibling["id"]] = f"{item_names.get(sibling['item_id'], '')}-{order}"
        biggest = conn.execute(
            "SELECT MAX(task_number) AS biggest FROM optimize_task WHERE script_name = ?",
            (script_name,),
        ).fetchone()["biggest"]
        task_number = int(biggest or 0) + 1
        cursor = conn.execute(
            """
            INSERT INTO optimize_task (
                script_name, task_number, task_name, description, max_rounds,
                status, optimize_count, stop_reason, original_prompt, final_prompt,
                notes_json, changes_json, experience, save_experience, applied,
                total, error, created_at, updated_at, guidance_text, directions_json
            ) VALUES (?, ?, ?, ?, ?, '排队中', 0, '', ?, ?, '[]', '[]', '', 0, 0, ?, '', ?, ?, ?, '[]')
            """,
            (
                script_name,
                task_number,
                name,
                note,
                rounds,
                original_prompt or "",
                original_prompt or "",
                len(items),
                now,
                now,
                guide,
            ),
        )
        task_id = cursor.lastrowid
        for index, item in enumerate(items):
            row = by_id[item["label_id"]]
            turns = json.loads(row["turns_json"] or "[]")
            turn_index = row["turn_index"]
            dialogue = row["dialogue_text"] or sample_dialogue(turns, turn_index)
            current = row["current_text"] or ""
            if not current and 0 <= turn_index < len(turns) and turns[turn_index].get("role") == "ai":
                current = turns[turn_index].get("text") or ""
            origin = row["label_status"] if row["label_status"] in MARK_STATUSES else "未测试"
            conn.execute(
                """
                INSERT INTO optimize_task_sample (
                    task_id, label_id, folder_name, item_name, sample_name, dialogue_text,
                    expected_text, note, current_text, origin_status, role,
                    latest_status, latest_reply, latest_reason, latest_seconds, latest_passed,
                    sort_order, patient_name, patient_info
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '等待', '', '', NULL, NULL, ?, ?, ?)
                """,
                (
                    task_id,
                    item["label_id"],
                    row["folder_name"],
                    row["item_name"],
                    sample_names.get(item["label_id"]) or f"{row['item_name']}-1",
                    dialogue,
                    row["expected_text"],
                    row["note"] or "",
                    current,
                    origin,
                    item["role"],
                    index,
                    row["patient_name"] or "",
                    row["patient_info"] or "",
                ),
            )
    return get_optimize_task(script_name, task_id)


def list_optimize_tasks(script_name: str) -> dict:
    init_db()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM optimize_task
            WHERE script_name = ?
            ORDER BY task_number DESC, id DESC
            """,
            (script_name,),
        ).fetchall()
        biggest = conn.execute(
            "SELECT MAX(task_number) AS biggest FROM optimize_task WHERE script_name = ?",
            (script_name,),
        ).fetchone()["biggest"]
    return {
        "tasks": [_optimize_task_dict(row) for row in rows],
        "next_number": int(biggest or 0) + 1,
    }


def list_all_optimize_tasks() -> dict:
    """所有话术下的优化任务，给左侧优化菜单用。"""
    init_db()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM optimize_task
            ORDER BY datetime(created_at) DESC, id DESC
            """
        ).fetchall()
    return {"tasks": [_optimize_task_dict(row) for row in rows]}


def get_optimize_task(script_name: str, task_id: int) -> dict:
    init_db()
    with connect() as conn:
        task = conn.execute(
            "SELECT * FROM optimize_task WHERE id = ? AND script_name = ?",
            (task_id, script_name),
        ).fetchone()
        if task is None:
            raise ValueError("没有找到这次优化")
        samples = conn.execute(
            "SELECT * FROM optimize_task_sample WHERE task_id = ? ORDER BY sort_order, id",
            (task_id,),
        ).fetchall()
        rounds = conn.execute(
            """
            SELECT * FROM optimize_round
            WHERE task_id = ?
            ORDER BY round_index, id
            """,
            (task_id,),
        ).fetchall()
        round_results: dict[int, list] = {}
        if rounds:
            round_ids = [row["id"] for row in rounds]
            marks = ",".join("?" for _ in round_ids)
            result_rows = conn.execute(
                f"""
                SELECT result.*, sample.sample_name, sample.role, sample.folder_name
                FROM optimize_round_result AS result
                JOIN optimize_task_sample AS sample ON sample.id = result.sample_id
                WHERE result.round_id IN ({marks})
                ORDER BY result.id
                """,
                round_ids,
            ).fetchall()
            for row in result_rows:
                round_results.setdefault(row["round_id"], []).append({
                    "sample_id": row["sample_id"],
                    "sample_name": row["sample_name"],
                    "folder_name": row["folder_name"],
                    "role": row["role"],
                    "passed": bool(row["passed"]),
                    "reply_text": row["reply_text"] or "",
                    "reason": row["reason"] or "",
                    "seconds": row["seconds"],
                    "status": row["status"] or "",
                })
    data = _optimize_task_dict(task)
    data["samples"] = [
        {
            "id": row["id"],
            "label_id": row["label_id"],
            "folder_name": row["folder_name"],
            "item_name": row["item_name"],
            "sample_name": row["sample_name"],
            "dialogue": row["dialogue_text"],
            "expected_text": row["expected_text"],
            "note": row["note"] or "",
            "current_text": row["current_text"] or "",
            "patient_name": row["patient_name"] if "patient_name" in row.keys() else "",
            "patient_info": row["patient_info"] if "patient_info" in row.keys() else "",
            "origin_status": (
                row["origin_status"] if row["origin_status"] in MARK_STATUSES else "未测试"
            ),
            "role": row["role"],
            "latest_status": row["latest_status"] or "等待",
            "latest_reply": row["latest_reply"] or "",
            "latest_reason": row["latest_reason"] or "",
            "latest_seconds": row["latest_seconds"],
            "latest_passed": (
                None if row["latest_passed"] is None else bool(row["latest_passed"])
            ),
        }
        for row in samples
    ]
    data["rounds"] = [
        {
            "id": row["id"],
            "round_index": row["round_index"],
            "prompt_used": row["prompt_used"] or "",
            "optimize_count_after": row["optimize_count_after"] or 0,
            "created_at": row["created_at"],
            "results": round_results.get(row["id"], []),
        }
        for row in rounds
    ]
    return data


def optimize_task_row(task_id: int) -> dict | None:
    init_db()
    with connect() as conn:
        row = conn.execute("SELECT * FROM optimize_task WHERE id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


def list_optimize_samples(task_id: int) -> list[dict]:
    init_db()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM optimize_task_sample
            WHERE task_id = ?
            ORDER BY sort_order, id
            """,
            (task_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def mark_optimize_task(task_id: int, status: str, now: str, error: str | None = None, **fields) -> None:
    init_db()
    allowed = {
        "optimize_count",
        "stop_reason",
        "original_prompt",
        "final_prompt",
        "notes_json",
        "changes_json",
        "experience",
        "save_experience",
        "applied",
        "trace_json",
        "guidance_text",
        "directions_json",
    }
    updates = ["status = ?", "updated_at = ?"]
    values: list = [status, now]
    if error is not None:
        updates.append("error = ?")
        values.append(error)
    for key, value in fields.items():
        if key not in allowed:
            continue
        updates.append(f"{key} = ?")
        values.append(value)
    values.append(task_id)
    with connect() as conn:
        conn.execute(
            f"UPDATE optimize_task SET {', '.join(updates)} WHERE id = ?",
            values,
        )


def save_optimize_sample_latest(
    sample_id: int,
    status: str,
    reply_text: str = "",
    reason: str = "",
    seconds: float | None = None,
    passed: bool | None = None,
) -> None:
    init_db()
    passed_value = None if passed is None else (1 if passed else 0)
    with connect() as conn:
        conn.execute(
            """
            UPDATE optimize_task_sample
            SET latest_status = ?, latest_reply = ?, latest_reason = ?,
                latest_seconds = ?, latest_passed = ?
            WHERE id = ?
            """,
            (status, reply_text or "", reason or "", seconds, passed_value, sample_id),
        )


def create_optimize_round(
    task_id: int,
    round_index: int,
    prompt_used: str,
    optimize_count_after: int,
    now: str,
) -> int:
    init_db()
    with connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO optimize_round (
                task_id, round_index, prompt_used, optimize_count_after, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (task_id, round_index, prompt_used or "", optimize_count_after, now),
        )
        return int(cursor.lastrowid)


def save_optimize_round_result(
    round_id: int,
    sample_id: int,
    passed: bool,
    reply_text: str,
    reason: str,
    seconds: float | None,
    status: str,
) -> None:
    init_db()
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO optimize_round_result (
                round_id, sample_id, passed, reply_text, reason, seconds, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                round_id,
                sample_id,
                1 if passed else 0,
                reply_text or "",
                reason or "",
                seconds,
                status or "",
            ),
        )


def append_optimize_trace(task_id: int, kind: str, text: str, now: str) -> None:
    """记下一步执行过程，方便页面回看。"""
    init_db()
    with connect() as conn:
        row = conn.execute(
            "SELECT trace_json FROM optimize_task WHERE id = ?",
            (task_id,),
        ).fetchone()
        if row is None:
            return
        try:
            steps = json.loads(row["trace_json"] or "[]")
        except (TypeError, ValueError, json.JSONDecodeError):
            steps = []
        if not isinstance(steps, list):
            steps = []
        steps.append({
            "at": now,
            "kind": kind or "步骤",
            "text": text or "",
        })
        conn.execute(
            "UPDATE optimize_task SET trace_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(steps, ensure_ascii=False), now, task_id),
        )


def mark_optimize_applied(script_name: str, task_id: int, now: str) -> dict:
    init_db()
    with connect() as conn:
        task = conn.execute(
            "SELECT * FROM optimize_task WHERE id = ? AND script_name = ?",
            (task_id, script_name),
        ).fetchone()
        if task is None:
            raise ValueError("没有找到这次优化")
        if task["status"] != "已完成":
            raise ValueError("这次优化还没做完，不能替换话术")
        if not (task["final_prompt"] or "").strip():
            raise ValueError("没有可替换的新话术")
        if task["applied"]:
            raise ValueError("这次优化已经替换过话术了")
        conn.execute(
            """
            UPDATE optimize_task
            SET applied = 1, updated_at = ?
            WHERE id = ?
            """,
            (now, task_id),
        )
    return get_optimize_task(script_name, task_id)


def _optimize_task_dict(row: sqlite3.Row) -> dict:
    keys = row.keys()

    def _json_field(name: str, default):
        raw = row[name] if name in keys else None
        if not raw:
            return default
        try:
            return json.loads(raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            return default

    return {
        "id": row["id"],
        "script_name": row["script_name"] if "script_name" in keys else "",
        "task_number": row["task_number"] if "task_number" in keys else 0,
        "task_name": row["task_name"] if "task_name" in keys else "",
        "description": row["description"] if "description" in keys else "",
        "max_rounds": row["max_rounds"] if "max_rounds" in keys else 3,
        "status": row["status"],
        "optimize_count": row["optimize_count"] if "optimize_count" in keys else 0,
        "stop_reason": row["stop_reason"] if "stop_reason" in keys else "",
        "original_prompt": row["original_prompt"] if "original_prompt" in keys else "",
        "final_prompt": row["final_prompt"] if "final_prompt" in keys else "",
        "notes": _json_field("notes_json", []),
        "changes": _json_field("changes_json", []),
        "trace": _json_field("trace_json", []),
        "experience": row["experience"] if "experience" in keys else "",
        "save_experience": bool(row["save_experience"]) if "save_experience" in keys else False,
        "applied": bool(row["applied"]) if "applied" in keys else False,
        "total": row["total"] if "total" in keys else 0,
        "error": row["error"] or "",
        "guidance_text": row["guidance_text"] if "guidance_text" in keys else "",
        "directions": _json_field("directions_json", []),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_sediment(script_name: str = "") -> dict:
    """本话术沉淀 + 全部话术沉淀。"""
    init_db()
    with connect() as conn:
        global_rows = conn.execute(
            """
            SELECT id, scope, script_name, text, created_at
            FROM sediment_item
            WHERE scope = 'global'
            ORDER BY id DESC
            """
        ).fetchall()
        script_rows = []
        if script_name:
            script_rows = conn.execute(
                """
                SELECT id, scope, script_name, text, created_at
                FROM sediment_item
                WHERE scope = 'script' AND script_name = ?
                ORDER BY id DESC
                """,
                (script_name,),
            ).fetchall()
    return {
        "global": [
            {
                "id": row["id"],
                "scope": row["scope"],
                "script_name": row["script_name"] or "",
                "text": row["text"] or "",
                "created_at": row["created_at"],
            }
            for row in global_rows
        ],
        "script": [
            {
                "id": row["id"],
                "scope": row["scope"],
                "script_name": row["script_name"] or "",
                "text": row["text"] or "",
                "created_at": row["created_at"],
            }
            for row in script_rows
        ],
    }


def add_sediment_items(items: list[dict], now: str) -> dict:
    """写入沉淀条目。每条可写本话术、全部话术，或两者都写。"""
    if not items:
        raise ValueError("请至少选一条要沉淀的方向")
    init_db()
    added = 0
    with connect() as conn:
        for raw in items:
            if not isinstance(raw, dict):
                continue
            text = str(raw.get("text") or "").strip()
            if not text:
                continue
            to_script = bool(raw.get("to_script"))
            to_global = bool(raw.get("to_global"))
            script_name = str(raw.get("script_name") or "").strip()
            if to_script:
                if not script_name:
                    raise ValueError("本话术沉淀需要话术名称")
                conn.execute(
                    """
                    INSERT INTO sediment_item (scope, script_name, text, created_at)
                    VALUES ('script', ?, ?, ?)
                    """,
                    (script_name, text, now),
                )
                added += 1
            if to_global:
                conn.execute(
                    """
                    INSERT INTO sediment_item (scope, script_name, text, created_at)
                    VALUES ('global', '', ?, ?)
                    """,
                    (text, now),
                )
                added += 1
    if not added:
        raise ValueError("请勾选要加入的沉淀，并填写方向内容")
    return {"added": added}


def get_marked_label_dialogue(
    script_name: str,
    folder_name: str,
    item_name: str,
    label_id: int,
) -> dict:
    """取一条标记样例的对话内容，用来按当前话术重新生成现有回复。"""
    init_db()
    with connect() as conn:
        folder = _folder_row(conn, script_name, folder_name)
        item = conn.execute(
            """
            SELECT id, turns_json, patient_name, patient_info
            FROM marked_item
            WHERE folder_id = ? AND name = ?
            """,
            (folder["id"], item_name),
        ).fetchone()
        if item is None:
            raise ValueError("没有找到这条标记")
        label = conn.execute(
            """
            SELECT id, turn_index, dialogue_text, current_text, expected_text, note
            FROM marked_label
            WHERE id = ? AND item_id = ?
            """,
            (label_id, item["id"]),
        ).fetchone()
        if label is None:
            raise ValueError("没有找到这条样例")
        turns = json.loads(item["turns_json"] or "[]")
        dialogue = label["dialogue_text"] or sample_dialogue(turns, label["turn_index"])
    return {
        "id": label["id"],
        "dialogue": dialogue or "",
        "current_text": label["current_text"] or "",
        "expected_text": label["expected_text"] or "",
        "note": label["note"] or "",
        "patient_name": item["patient_name"] or "",
        "patient_info": item["patient_info"] or "",
    }


def extract_optimize_directions(notes: list) -> list[str]:
    """从优化说明里抽出可编辑的修改方向条目。"""
    directions: list[str] = []
    seen: set[str] = set()
    for raw in notes or []:
        text = str(raw or "").strip()
        if not text:
            continue
        if text.startswith("基线正确率"):
            continue
        if text.startswith("改写失败"):
            continue
        if "优化方向：" in text:
            text = text.split("优化方向：", 1)[-1].strip()
        if not text or text in seen:
            continue
        seen.add(text)
        directions.append(text)
    return directions


def save_optimize_directions(script_name: str, task_id: int, directions: list, now: str) -> dict:
    cleaned: list[str] = []
    for raw in directions or []:
        text = str(raw or "").strip()
        if text:
            cleaned.append(text)
    init_db()
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM optimize_task WHERE id = ? AND script_name = ?",
            (task_id, script_name),
        ).fetchone()
        if row is None:
            raise ValueError("没有找到这次优化")
        conn.execute(
            """
            UPDATE optimize_task
            SET directions_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (json.dumps(cleaned, ensure_ascii=False), now, task_id),
        )
    return get_optimize_task(script_name, task_id)
