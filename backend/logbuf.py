"""AI 에이전트 실시간 로그용 인메모리 버퍼."""
from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
_logs: deque[dict] = deque(maxlen=100)


def log(agent: str, message: str, level: str = "info") -> None:
    _logs.append({"time": datetime.now(KST).strftime("%H:%M:%S"),
                  "agent": agent, "level": level, "message": message})


def get_logs() -> list[dict]:
    return list(_logs)
