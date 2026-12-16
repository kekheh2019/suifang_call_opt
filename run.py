"""在项目根目录运行：python run.py ，然后打开浏览器。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

import uvicorn
from app import app
import db
import storage

if __name__ == "__main__":
    db.interrupt_running_tasks(storage.now_text())
    print("打开浏览器访问 http://127.0.0.1:8765")
    uvicorn.run(app, host="127.0.0.1", port=8765)
