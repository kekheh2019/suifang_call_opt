"""按文件夹保存话术、集合和测试样例。

目录是：

data/scripts/话术名称/script.json
data/scripts/话术名称/history/时间.json
data/scripts/话术名称/collections/集合名称/未测试/样例名称.json
data/scripts/话术名称/collections/集合名称/未测试通过/样例名称.json
data/scripts/话术名称/collections/集合名称/测试通过/样例名称.json
"""

from __future__ import annotations

import json
import shutil
import threading
from datetime import datetime
from pathlib import Path

import db
from defaults import DEFAULT_SYSTEM_PROMPT, STATUS_FOLDERS

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
SCRIPTS = DATA / "scripts"
SETTINGS_PATH = DATA / "settings.json"
EXAMPLES = ROOT / "chat_samples"

_LOCK = threading.Lock()
_BAD = set('\\/:*?"<>|')


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _read_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def check_name(name: str, label: str) -> str:
    """名称会变成文件夹或文件名，所以去掉首尾空格并拒绝特殊符号。"""
    cleaned = (name or "").strip()
    if not cleaned:
        raise ValueError(f"请填写{label}")
    if cleaned in {".", ".."} or cleaned.endswith(".") or cleaned.endswith(" "):
        raise ValueError(f"{label}不能以点或空格结尾")
    bad = [ch for ch in cleaned if ch in _BAD]
    if bad:
        raise ValueError(f"{label}不能包含这些符号：{' '.join(sorted(set(bad)))}")
    return cleaned


def default_settings() -> dict:
    return {
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "model": "",
        "max_reply_chars": 100,
    }


def _load_env_file(path: Path) -> dict:
    """读取 .env。空行和 # 开头的说明行跳过。"""
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def get_settings() -> dict:
    """模型配置只从项目根目录的 .env 读取，每次调用都重新读，改完保存即可。"""
    env = _load_env_file(ROOT / ".env")
    merged = default_settings()
    if env.get("OPENAI_BASE_URL", "").strip():
        merged["base_url"] = env["OPENAI_BASE_URL"].strip()
    if "OPENAI_API_KEY" in env:
        merged["api_key"] = env["OPENAI_API_KEY"].strip()
    if env.get("OPENAI_MODEL", "").strip():
        merged["model"] = env["OPENAI_MODEL"].strip()
    if env.get("MAX_REPLY_CHARS", "").strip():
        try:
            merged["max_reply_chars"] = int(env["MAX_REPLY_CHARS"].strip())
        except ValueError:
            merged["max_reply_chars"] = 100
    if merged["max_reply_chars"] < 1:
        merged["max_reply_chars"] = 100
    return merged


def public_settings() -> dict:
    data = get_settings()
    key = data.get("api_key") or ""
    return {
        "base_url": data["base_url"],
        "model": data["model"],
        "max_reply_chars": data["max_reply_chars"],
        "has_key": bool(key),
        "key_tail": key[-4:] if len(key) >= 4 else "",
    }


def save_settings(payload: dict) -> dict:
    with _LOCK:
        current = _read_json(SETTINGS_PATH, default_settings())
        merged = default_settings()
        merged.update(current)
        for field in ("base_url", "model"):
            if field in payload and payload[field] is not None:
                merged[field] = str(payload[field]).strip()
        if "max_reply_chars" in payload and payload["max_reply_chars"] not in (None, ""):
            merged["max_reply_chars"] = int(payload["max_reply_chars"])
        # 空白密钥表示不改原来的钥匙。
        if payload.get("api_key"):
            merged["api_key"] = str(payload["api_key"]).strip()
        _write_json(SETTINGS_PATH, merged)
    return public_settings()


def _script_dir(name: str) -> Path:
    return SCRIPTS / name


def _script_path(name: str) -> Path:
    return _script_dir(name) / "script.json"


def _import_old_scripts() -> None:
    """文件夹里已有的话术补进话术表，避免以前注册的记录丢了。"""
    if not SCRIPTS.exists():
        return
    for folder in SCRIPTS.iterdir():
        path = folder / "script.json"
        if not path.exists():
            continue
        data = _read_json(path, {})
        name = data.get("name") or folder.name
        db.upsert_from_file(
            name,
            data.get("system_prompt") or DEFAULT_SYSTEM_PROMPT,
            data.get("script_prompt") or "",
            data.get("updated_at") or now_text(),
        )


def list_scripts() -> list[dict]:
    with _LOCK:
        _import_old_scripts()
        rows = db.list_script_rows()
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "updated_at": row["updated_at"],
        }
        for row in rows
    ]


def get_script(name: str) -> dict:
    name = check_name(name, "话术名称")
    with _LOCK:
        row = db.get_script_row(name)
        if row is None:
            raise ValueError("没有找到这套话术")
        return _row_to_script(row)


def create_script(name: str, system_prompt: str, script_prompt: str) -> dict:
    name = check_name(name, "名称")
    script_prompt = (script_prompt or "").strip()
    if not script_prompt:
        raise ValueError("请填写话术指令")
    system_prompt = (system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT
    with _LOCK:
        if db.get_script_row(name):
            raise ValueError("这个名称已经有了")
        now = now_text()
        row = db.insert_script(name, system_prompt, script_prompt, now)
        data = _row_to_script(row)
        _write_json(_script_path(name), data)
        _ensure_collection_dirs(_script_dir(name) / "collections")
        return data


def _row_to_script(row: dict) -> dict:
    from llm import script_variable_flags

    script_prompt = row["script_instruction"]
    flags = script_variable_flags(script_prompt)
    return {
        "id": row.get("id"),
        "name": row["name"],
        "system_prompt": row["system_instruction"],
        "script_prompt": script_prompt,
        "updated_at": row["updated_at"],
        "has_name": flags["has_name"],
        "has_patient_info": flags["has_patient_info"],
    }


def update_script(name: str, payload: dict) -> dict:
    name = check_name(name, "话术名称")
    with _LOCK:
        path = _script_path(name)
        if not path.exists():
            raise ValueError("没有找到这套话术")
        data = _read_json(path, {})
        new_name = name
        if "name" in payload and payload["name"] is not None:
            new_name = check_name(payload["name"], "话术名称")
        if new_name != name and (_script_path(new_name).exists() or db.get_script_row(new_name)):
            raise ValueError("这个名称已经有了")
        if "system_prompt" in payload and payload["system_prompt"] is not None:
            system_prompt = str(payload["system_prompt"]).strip()
            if not system_prompt:
                raise ValueError("系统 prompt 不能为空")
            data["system_prompt"] = system_prompt
        if "script_prompt" in payload and payload["script_prompt"] is not None:
            script_prompt = str(payload["script_prompt"]).strip()
            if not script_prompt:
                raise ValueError("请填写话术 prompt")
            if script_prompt != data.get("script_prompt"):
                _archive_prompt(name, data.get("script_prompt", ""), "修改前自动留下的旧话术")
            data["script_prompt"] = script_prompt
        data["name"] = new_name
        data["updated_at"] = now_text()
        if new_name != name and _script_dir(name).exists():
            _script_dir(name).rename(_script_dir(new_name))
        _write_json(_script_path(new_name), data)
        db.update_script_row(
            name,
            new_name,
            data.get("system_prompt") or DEFAULT_SYSTEM_PROMPT,
            data.get("script_prompt") or "",
            data["updated_at"],
        )
        return data


def delete_script(name: str) -> None:
    name = check_name(name, "话术名称")
    with _LOCK:
        row = db.get_script_row(name)
        folder = _script_dir(name)
        if row is None and not folder.exists():
            raise ValueError("没有找到这套话术")
        db.delete_script_row(name)
        if folder.exists():
            shutil.rmtree(folder)


def _archive_prompt(script_name: str, text: str, note: str) -> None:
    if not text:
        return
    stamp = datetime.now().strftime("%Y%m%d%H%M%S%f")
    _write_json(
        _script_dir(script_name) / "history" / f"{stamp}.json",
        {"script_prompt": text, "note": note, "created_at": now_text()},
    )


def list_history(script_name: str) -> list[dict]:
    script_name = check_name(script_name, "话术名称")
    with _LOCK:
        folder = _script_dir(script_name) / "history"
        if not folder.exists():
            return []
        items = []
        for path in sorted(folder.glob("*.json"), reverse=True):
            data = _read_json(path, {})
            data["id"] = path.stem
            items.append(data)
        return items


def restore_history(script_name: str, history_id: str) -> dict:
    script_name = check_name(script_name, "话术名称")
    with _LOCK:
        path = _script_dir(script_name) / "history" / f"{history_id}.json"
        if not path.exists():
            raise ValueError("没有找到这条历史话术")
        old = _read_json(path, {})
        script = _read_json(_script_path(script_name), {})
        _archive_prompt(script_name, script.get("script_prompt", ""), "找回历史前留下的话术")
        script["script_prompt"] = old.get("script_prompt", "")
        script["updated_at"] = now_text()
        _write_json(_script_path(script_name), script)
        return script


def apply_prompt(script_name: str, script_prompt: str, note: str) -> dict:
    script_name = check_name(script_name, "话术名称")
    script_prompt = (script_prompt or "").strip()
    if not script_prompt:
        raise ValueError("新话术是空的")
    with _LOCK:
        row = db.get_script_row(script_name)
        if row is None:
            raise ValueError("没有找到这套话术")
        script = _row_to_script(row)
        path = _script_path(script_name)
        if path.exists():
            file_data = _read_json(path, {})
            if file_data.get("system_prompt"):
                script["system_prompt"] = file_data["system_prompt"]
        old_prompt = script.get("script_prompt", "")
        if old_prompt and old_prompt != script_prompt:
            _archive_prompt(script_name, old_prompt, note or "换成优化后的话术前留下的旧话术")
        script["script_prompt"] = script_prompt
        script["updated_at"] = now_text()
        _write_json(path, script)
        db.update_script_row(
            script_name,
            script_name,
            script.get("system_prompt") or DEFAULT_SYSTEM_PROMPT,
            script_prompt,
            script["updated_at"],
        )
        return script


def _collection_dir(script_name: str, collection_name: str) -> Path:
    return _script_dir(script_name) / "collections" / collection_name


def _ensure_status_dirs(folder: Path) -> None:
    for status in STATUS_FOLDERS:
        (folder / status).mkdir(parents=True, exist_ok=True)


def _ensure_collection_dirs(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)


def list_collections(script_name: str) -> list[dict]:
    script_name = check_name(script_name, "话术名称")
    with _LOCK:
        folder = _script_dir(script_name) / "collections"
        if not folder.exists():
            return []
        items = []
        for child in folder.iterdir():
            if not child.is_dir():
                continue
            meta_path = child / "collection.json"
            meta = _read_json(meta_path, {})
            items.append({
                "name": child.name,
                "created_at": meta.get("created_at", ""),
            })
        items.sort(key=lambda item: item["created_at"], reverse=True)
        return items


def create_collection(script_name: str, collection_name: str) -> dict:
    script_name = check_name(script_name, "话术名称")
    collection_name = check_name(collection_name, "集合名称")
    with _LOCK:
        if not _script_path(script_name).exists():
            raise ValueError("没有找到这套话术")
        folder = _collection_dir(script_name, collection_name)
        if folder.exists():
            raise ValueError("这个集合名称已经有了")
        _ensure_status_dirs(folder)
        meta = {"name": collection_name, "created_at": now_text()}
        _write_json(folder / "collection.json", meta)
        return meta


def delete_collection(script_name: str, collection_name: str) -> None:
    script_name = check_name(script_name, "话术名称")
    collection_name = check_name(collection_name, "集合名称")
    with _LOCK:
        folder = _collection_dir(script_name, collection_name)
        if not folder.exists():
            raise ValueError("没有找到这个集合")
        shutil.rmtree(folder)


def _sample_file(script_name: str, collection_name: str, status: str, sample_name: str) -> Path:
    return _collection_dir(script_name, collection_name) / status / f"{sample_name}.json"


def _find_sample_path(script_name: str, collection_name: str, sample_name: str) -> Path | None:
    for status in STATUS_FOLDERS:
        path = _sample_file(script_name, collection_name, status, sample_name)
        if path.exists():
            return path
    return None


def list_samples(script_name: str, collection_name: str, status: str | None = None, must_only: bool = False) -> list[dict]:
    script_name = check_name(script_name, "话术名称")
    collection_name = check_name(collection_name, "集合名称")
    if status and status not in STATUS_FOLDERS:
        raise ValueError("没有这个结果文件夹")
    with _LOCK:
        folder = _collection_dir(script_name, collection_name)
        if not folder.exists():
            raise ValueError("没有找到这个集合")
        statuses = [status] if status else list(STATUS_FOLDERS)
        items = []
        for one in statuses:
            status_dir = folder / one
            if not status_dir.exists():
                continue
            for path in status_dir.glob("*.json"):
                data = _read_json(path, {})
                data["status"] = one
                data["name"] = data.get("name") or path.stem
                if must_only and not data.get("must_test"):
                    continue
                items.append(data)
        items.sort(key=lambda item: item.get("updated_at", ""), reverse=True)
        return items


def get_sample(script_name: str, collection_name: str, sample_name: str) -> dict:
    script_name = check_name(script_name, "话术名称")
    collection_name = check_name(collection_name, "集合名称")
    sample_name = check_name(sample_name, "样例名称")
    with _LOCK:
        path = _find_sample_path(script_name, collection_name, sample_name)
        if path is None:
            raise ValueError("没有找到这条测试样例")
        data = _read_json(path, {})
        data["status"] = path.parent.name
        return data


def save_sample(script_name: str, collection_name: str, payload: dict, status: str | None = None) -> dict:
    """按名称保存。同名就是更新。结果变了就挪到对应文件夹。"""
    script_name = check_name(script_name, "话术名称")
    collection_name = check_name(collection_name, "集合名称")
    sample_name = check_name(payload.get("name", ""), "样例名称")
    target_status = status or payload.get("status") or "未测试"
    if target_status not in STATUS_FOLDERS:
        raise ValueError("没有这个结果文件夹")
    with _LOCK:
        folder = _collection_dir(script_name, collection_name)
        if not folder.exists():
            raise ValueError("没有找到这个集合")
        _ensure_status_dirs(folder)
        old_path = _find_sample_path(script_name, collection_name, sample_name)
        old = _read_json(old_path, {}) if old_path else {}
        data = {
            "name": sample_name,
            "history_text": payload.get("history_text", old.get("history_text", "")),
            "original_text": payload.get("original_text", old.get("original_text", "")),
            "expected_text": payload.get("expected_text", old.get("expected_text", "")),
            "expected_finished": bool(payload.get("expected_finished", old.get("expected_finished", False))),
            "rules": payload.get("rules", old.get("rules", [])),
            "note": payload.get("note", old.get("note", "")),
            "call_score": payload.get("call_score", old.get("call_score", "")),
            "call_comment": payload.get("call_comment", old.get("call_comment", "")),
            "must_test": bool(payload.get("must_test", old.get("must_test", False))),
            "call_id": payload.get("call_id", old.get("call_id", "")),
            "background": payload.get("background", old.get("background", "")),
            "last_result": payload.get("last_result", old.get("last_result")),
            "updated_at": now_text(),
        }
        if old_path and old_path.parent.name != target_status:
            old_path.unlink()
        _write_json(_sample_file(script_name, collection_name, target_status, sample_name), data)
        data["status"] = target_status
        return data


def delete_sample(script_name: str, collection_name: str, sample_name: str) -> None:
    script_name = check_name(script_name, "话术名称")
    collection_name = check_name(collection_name, "集合名称")
    sample_name = check_name(sample_name, "样例名称")
    with _LOCK:
        path = _find_sample_path(script_name, collection_name, sample_name)
        if path is None:
            raise ValueError("没有找到这条测试样例")
        path.unlink()


def save_run(script_name: str, collection_name: str, run: dict) -> dict:
    script_name = check_name(script_name, "话术名称")
    collection_name = check_name(collection_name, "集合名称")
    with _LOCK:
        folder = _collection_dir(script_name, collection_name)
        if not folder.exists():
            raise ValueError("没有找到这个集合")
        run_id = datetime.now().strftime("%Y%m%d%H%M%S%f")
        run["id"] = run_id
        run["created_at"] = now_text()
        _write_json(folder / "_runs" / f"{run_id}.json", run)
        return run


def latest_run(script_name: str, collection_name: str) -> dict | None:
    script_name = check_name(script_name, "话术名称")
    collection_name = check_name(collection_name, "集合名称")
    with _LOCK:
        folder = _collection_dir(script_name, collection_name) / "_runs"
        if not folder.exists():
            return None
        files = sorted(folder.glob("*.json"), reverse=True)
        if not files:
            return None
        return _read_json(files[0], {})


def list_examples() -> list[str]:
    if not EXAMPLES.exists():
        return []
    return sorted(path.name for path in EXAMPLES.glob("*.txt"))


def read_example(filename: str) -> str:
    # 只允许读取 chat_samples 里的 txt，避免把别的文件读出来。
    safe = Path(filename).name
    path = EXAMPLES / safe
    if path.suffix.lower() != ".txt" or not path.exists():
        raise ValueError("没有找到这个例子")
    return path.read_text(encoding="utf-8")
