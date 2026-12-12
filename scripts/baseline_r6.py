"""r6 데이터셋으로 일반 모델(로지스틱 · 결정 트리 · 부스팅)을 학습해 Laya r6 와 같은 test 로 비교.

  python scripts/baseline_r6.py <저장소 폴더>
필요: scikit-learn(requirements 에 없음), runs/2026-12-07_r6/pred_test_fp16.jsonl(git 밖 — 집 PC 또는 drive_export 의 결과 묶음)."""
import gzip, json, sys, time, pickle
import numpy as np
from sklearn.tree import DecisionTreeClassifier
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler

ROOT = sys.argv[1]  # helpai-decision
DS = ROOT + "/datasets/2026-12-07_r6/"
PRED = ROOT + "/runs/2026-12-07_r6/pred_test_fp16.jsonl"


def rows(split):
    with gzip.open(DS + split + ".jsonl.gz", "rt", encoding="utf-8") as f, \
         gzip.open(DS + split + ".meta.jsonl.gz", "rt", encoding="utf-8") as g:
        for a, b in zip(f, g):
            yield json.loads(a), json.loads(b)


KEYS = None
CATS = {}


def feat(snap):
    out = {}
    for k, v in snap.items():
        if k == "local_time":
            hh, mm = v[11:13], v[14:16]
            out["hour"] = int(hh) + int(mm) / 60.0
        elif isinstance(v, bool):
            out[k] = float(v)
        elif isinstance(v, (int, float)):
            out[k] = float(v)
        elif v is None:
            out[k] = np.nan
        elif isinstance(v, list):
            nums = [x for x in v if isinstance(x, (int, float))]
            out[k + "_n"] = float(len(v))
            out[k + "_min"] = float(min(nums)) if nums else np.nan
            out[k + "_max"] = float(max(nums)) if nums else np.nan
        elif isinstance(v, str):
            d = CATS.setdefault(k, {})
            out[k] = float(d.setdefault(v, len(d)))
        else:
            out[k] = np.nan
    return out


def load(split):
    X, Y, ids, src = [], {}, [], []
    for r, m in rows(split):
        X.append(feat(m["snapshot"]))
        ids.append(m["id"]); src.append(m["source"])
        for q, g in r["gold"].items():
            p = g["probabilities"]
            Y.setdefault(q, []).append(max(p, key=p.get))
    return X, Y, ids, np.array(src)


Xtr, Ytr, _, src_tr = load("train")
Xte, Yte, ids_te, src_te = load("test")
keys = sorted({k for d in Xtr + Xte for k in d})
to_mat = lambda X: np.array([[d.get(k, np.nan) for k in keys] for d in X])
Mtr, Mte = to_mat(Xtr), to_mat(Xte)
Q = sorted(Ytr)
print("features", len(keys), "train", len(Mtr), "test", len(Mte), "real test", int((src_te == "replay").sum()))

# Laya r6 on same test
laya = {}
for l in open(PRED, encoding="utf-8"):
    r = json.loads(l)
    laya[r["id"]] = {q: max(p, key=p.get) for q, p in r["pred"].items()}


def acc(pred, gold, mask):
    pred, gold = np.asarray(pred)[mask], np.asarray(gold)[mask]
    return (pred == gold).mean()


all_m = np.ones(len(ids_te), bool); real_m = src_te == "replay"
res = {}
res["Laya r6"] = {q: (acc([laya[i][q] for i in ids_te], Yte[q], all_m),
                      acc([laya[i][q] for i in ids_te], Yte[q], real_m)) for q in Q}

models = {
    "로지스틱(선형)": lambda: make_pipeline(SimpleImputer(strategy="constant", fill_value=-999, keep_empty_features=True), StandardScaler(), LogisticRegression(max_iter=2000)),
    "결정 트리": lambda: DecisionTreeClassifier(random_state=0),
    "부스팅(HistGB)": lambda: HistGradientBoostingClassifier(random_state=0, max_iter=300),
}
info = {}
for name, mk in models.items():
    t0 = time.time(); res[name] = {}; size = 0; inf = 0
    for q in Q:
        m = mk().fit(Mtr, Ytr[q])
        t1 = time.time(); p = m.predict(Mte); inf += time.time() - t1
        size += len(pickle.dumps(m))
        res[name][q] = (acc(p, Yte[q], all_m), acc(p, Yte[q], real_m))
    info[name] = (time.time() - t0, size, inf / len(Mte) * 1000)

# 데이터 출처별: 합성만 / 실제만 학습 (부스팅)
for label, mask in [("부스팅 · 합성만 학습", src_tr == "synth"), ("부스팅 · 실제만 학습", src_tr == "replay")]:
    res[label] = {}
    for q in Q:
        y = np.asarray(Ytr[q])[mask]
        if len(set(y)) < 2:
            p = np.full(len(Mte), y[0], dtype=object)
        else:
            p = HistGradientBoostingClassifier(random_state=0, max_iter=300).fit(Mtr[mask], y).predict(Mte)
        res[label][q] = (acc(p, Yte[q], all_m), acc(p, Yte[q], real_m))
    print(label, "train rows", int(mask.sum()))

print("\n질문별 정확도 (전체 test 5,038 / 실제 test 261)")
print("모델".ljust(22), " ".join(q[:10].rjust(15) for q in Q))
for name, d in res.items():
    print(name.ljust(22), " ".join(f"{d[q][0]:.4f}/{d[q][1]:.3f}".rjust(15) for q in Q))
print("\n최저(전체 test)")
for name, d in res.items():
    print(name.ljust(22), f"{min(v[0] for v in d.values()):.4f}", f"실제 최저 {min(v[1] for v in d.values()):.3f}")
print("\n학습시간 s · 모델 크기 KB(7 질문 합) · 1건 추론 ms")
for n, (t, s, i) in info.items():
    print(n.ljust(22), f"{t:.1f}s", f"{s/1024:.0f}KB", f"{i:.4f}ms")

# ---- 공정 비교: Laya 가 받는 판정 문장(기준과의 비교 · 추세)을 단어 특징으로 더한 부스팅 ----
from sklearn.feature_extraction.text import CountVectorizer
import re
def field_text(state):
    parts = []
    for k, v in state.items():
        words = re.findall(r"[a-z_]+", str(v).lower())
        parts.append(" ".join(f"{k}__{w}" for w in words))
    return " | ".join(parts)
def texts(split):
    return [field_text(r["state"]) for r, m in rows(split)]
cv = CountVectorizer(token_pattern=r"[^ |]+", ngram_range=(1, 3), min_df=20, max_features=1500, binary=True)
Ttr = cv.fit_transform(texts("train")).toarray().astype(np.float32)
Tte = cv.transform(texts("test")).toarray().astype(np.float32)
Ftr, Fte = np.hstack([Mtr, Ttr]), np.hstack([Mte, Tte])
print("\n판정 문장 단어 특징", Ttr.shape[1])
for name, mk in [("결정 트리 + 판정 문장", lambda: DecisionTreeClassifier(random_state=0)),
                 ("부스팅 + 판정 문장", lambda: HistGradientBoostingClassifier(random_state=0, max_iter=300))]:
    t0 = time.time(); d = {}; size = 0
    for q in Q:
        m = mk().fit(Ftr, Ytr[q]); p = m.predict(Fte); size += len(pickle.dumps(m))
        d[q] = (acc(p, Yte[q], all_m), acc(p, Yte[q], real_m))
    print(name.ljust(22), " ".join(f"{d[q][0]:.4f}/{d[q][1]:.3f}".rjust(15) for q in Q),
          f"| 최저 {min(v[0] for v in d.values()):.4f} 실제최저 {min(v[1] for v in d.values()):.3f} | {time.time()-t0:.0f}s {size/1024:.0f}KB")
