"""刚评过的截图留一天：按钮带着编号再发指令，不用重新发图"""
import json
import re
import time
import uuid
from typing import Any, Dict, Tuple

from .resource import MAIN_PATH

RECENT_PATH = MAIN_PATH / "recent"
KEEP_SECONDS = 86400
REF_PATTERN = r"#[0-9a-f]{6}"
_REF_RE = re.compile(rf"\s*({REF_PATTERN})\s*$")


def split_ref(text: str) -> Tuple[str, str]:
    """从指令末尾拆出编号，返回 (去掉编号的指令, 编号)"""
    match = _REF_RE.search(text)
    return (text[: match.start()], match[1]) if match else (text, "")


def save(record: Dict[str, Any]) -> str:
    """存一次评分，返回编号；顺带清掉过期的"""
    now = time.time()
    RECENT_PATH.mkdir(parents=True, exist_ok=True)
    for path in RECENT_PATH.iterdir():
        if now - path.stat().st_mtime > KEEP_SECONDS:
            path.unlink(missing_ok=True)
    ref = uuid.uuid4().hex[:6]
    (RECENT_PATH / f"{ref}.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return f"#{ref}"


def load(ref: str) -> Dict[str, Any]:
    """编号对应的那次评分，过期或没有编号时是空的"""
    path = RECENT_PATH / f"{ref[1:]}.json"
    if not ref or not path.exists() or time.time() - path.stat().st_mtime > KEEP_SECONDS:
        return {}
    return json.loads(path.read_text(encoding="utf-8"))
