# Laya 학습 진행 화면 — 표준 라이브러리만. 127.0.0.1:8099 에서만 열린다.
#   F:\helpai-train\.venv\Scripts\python.exe F:\helpai-train\monitor\monitor.py 2026-11-28_r1
# 읽는 것: logs\train_<rev>.log (손실·에폭) · logs\train_<rev>_gpu.csv (GPU) · logs\post_<rev>.json (학습 뒤 단계)
import json
import math
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REV = sys.argv[1] if len(sys.argv) > 1 else "2026-11-28_r1"
LOGS = Path(r"F:\helpai-train\logs")
PAGE = (Path(__file__).parent / "monitor.html").read_text(encoding="utf-8")
RE_BUDGET = re.compile(r"optimizer budget: (\d+) train item.*micro_batch (\d+) x grad_accum (\d+)\), (\d+) optimizer updates over (\d+) epoch")
RE_STEP = re.compile(r"^epoch (\d+)/(\d+) step (\d+) loss (-?[\d.]+)")
RE_MEAN = re.compile(r"^epoch (\d+)/(\d+) mean loss (-?[\d.]+)")
RE_DONE = re.compile(r"학습 끝 ([\d.]+) 분")
RE_EVAL = re.compile(r"^(Accuracy|Loss|ECE|Brier \(multi-class\)|Mean Confidence)\s+(-?[\d.]+)\s+(-?[\d.]+)")
samples = []   # (wall, global_step) — 속도 계산용


def parse():
    log = LOGS / ("train_%s.log" % REV)
    st = {"rev": REV, "phase": "대기", "points": [], "epoch_means": [], "eval": {}, "done_min": None}
    if not log.exists():
        return st
    st["phase"] = "준비"
    st["started"] = log.stat().st_ctime
    per_epoch = total = epochs = None
    last_e, last_s, offset = 0, 0, 0
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        m = RE_BUDGET.search(line)
        if m:
            items, mb = int(m.group(1)), int(m.group(2))
            epochs = int(m.group(5))
            per_epoch = math.ceil(items / mb)
            total = per_epoch * epochs
            st.update(train_items=items, micro_batch=mb, epochs=epochs, updates=int(m.group(4)))
            continue
        m = RE_STEP.match(line)
        if m:
            e, s, loss = int(m.group(1)), int(m.group(3)), float(m.group(4))
            if e != last_e:
                offset = (e - 1) * per_epoch if (per_epoch and s <= per_epoch) else 0
                last_e = e
            g = offset + s if (per_epoch and s <= per_epoch) else s
            st["points"].append([g, loss, e])
            st["phase"] = "학습"
            continue
        m = RE_MEAN.match(line)
        if m:
            st["epoch_means"].append([int(m.group(1)), float(m.group(3))])
            continue
        m = RE_EVAL.match(line)
        if m:
            st["eval"][m.group(1)] = [float(m.group(2)), float(m.group(3))]
            st["phase"] = "평가"
            continue
        m = RE_DONE.search(line)
        if m:
            st["done_min"] = float(m.group(1))
            st["phase"] = "학습 끝"
    st["total_steps"] = total
    if st["points"]:
        g = st["points"][-1][0]
        now = time.time()
        if not samples or samples[-1][1] != g:
            samples.append((now, g))
        recent = [x for x in samples if now - x[0] < 1200] or samples
        rate = None
        if len(recent) >= 2 and recent[-1][1] > recent[0][1]:
            rate = (recent[-1][1] - recent[0][1]) / max(1e-6, recent[-1][0] - recent[0][0])
        # 스텝 줄을 두 번 이상 직접 본 뒤에만 속도를 낸다(로그에 시각이 없고, 첫 줄 시각은 학습 전 평가 수 분을 포함한다)
        st["rate"] = rate
        st["global_step"] = g
        if total and rate and st["phase"] == "학습":
            st["eta_s"] = (total - g) / rate
    return st


def gpu():
    f = LOGS / ("train_%s_gpu.csv" % REV)
    rows = []
    if f.exists():
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines()[-240:]:
            p = [x.strip() for x in line.split(",")]
            if len(p) >= 4:
                try:
                    rows.append([p[0][11:19], int(p[1].split()[0]), int(p[2].split()[0]), int(p[3])])
                except (ValueError, IndexError):
                    pass
    return rows


def post():
    f = LOGS / ("post_%s.json" % REV)
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/status"):
            body = json.dumps({"train": parse(), "gpu": gpu(), "post": post(), "now": time.time()}).encode()
            ctype = "application/json"
        else:
            body, ctype = PAGE.encode("utf-8"), "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    print("monitor http://127.0.0.1:8099  rev=%s" % REV, flush=True)
    ThreadingHTTPServer(("127.0.0.1", 8099), H).serve_forever()
