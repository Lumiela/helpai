# -*- coding: utf-8 -*-
"""기록 — /data/plug-agent/logs/plug-YYYY-MM-DD.jsonl (KST 날짜). 설계 §10.

한 줄 = 사건 하나. 비밀(비밀번호·키)은 넣지 않는다. 화면용으로 최근 기록을 메모리에도 둔다.
"""
import json
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

KST = timezone(timedelta(hours=9))


def kst_iso(t: Optional[float] = None) -> str:
    return datetime.fromtimestamp(time.time() if t is None else t, KST).isoformat(timespec="seconds")


class JsonlLog:
    def __init__(self, log_dir: Path, keep: int = 300, clock=time.time):
        self.dir = Path(log_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.recent = deque(maxlen=keep)
        self._lock = threading.Lock()
        self._clock = clock

    def path_for(self, t: float) -> Path:
        return self.dir / ("plug-%s.jsonl" % datetime.fromtimestamp(t, KST).strftime("%Y-%m-%d"))

    def write(self, event: str, **fields) -> dict:
        t = self._clock()
        rec = {"t": kst_iso(t), "event": event}
        rec.update({k: v for k, v in fields.items() if v is not None})
        line = json.dumps(rec, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            with open(self.path_for(t), "a", encoding="utf-8") as f:
                f.write(line + "\n")
            self.recent.append(rec)
        return rec

    def tail(self, limit: int = 100, cube: Optional[str] = None):
        with self._lock:
            items = [r for r in self.recent if cube is None or r.get("cube") == cube]
        return items[-limit:][::-1]
