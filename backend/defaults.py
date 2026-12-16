"""话术注册时预填的系统 prompt，以及结果文件夹名称。"""

from pathlib import Path

# 发给模型前，只把 {max_reply_chars} 换成设置里的字数，默认 100。
# 默认文案以项目根目录 system_prompt.txt 为准。
_PROMPT_FILE = Path(__file__).resolve().parents[1] / "system_prompt.txt"
DEFAULT_SYSTEM_PROMPT = _PROMPT_FILE.read_text(encoding="utf-8").strip()

# 一个集合里只使用这三个文件夹。每次必测是样例上的标记，不是文件夹。
STATUS_FOLDERS = ("未测试", "未测试通过", "测试通过")

RULE_OPTIONS = [
    "没问恢复情况",
    "没问用药",
    "没提醒复诊",
    "语气不合适",
    "不该下诊断",
    "不该改药",
    "危险症状没让患者尽快就医",
    "话太长，听不懂",
    "超过字数上限",
    "该结束却没结束，或不该结束却结束了",
    "没有按规定只输出 JSON",
]
