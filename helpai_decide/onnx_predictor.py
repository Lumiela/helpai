# -*- coding: utf-8 -*-
"""
ONNX 로 Laya 답 받기 — @receptron/laya (src/sequence.ts · src/laya.ts) 를 파이썬으로 옮긴 것.

쓰임
  - 집 PC: FP16/fp32 ONNX 를 GPU(CUDA) 로 평가 (edge 서버는 CPU 전용이라 느리다)
  - 젯슨 GPU 경로(docs/01 §3-1 B): Python 3.8 + onnxruntime-gpu 에서 그대로 쓴다
    → 3.8 문법만 쓴다 (list[int] 같은 표기·removeprefix 없음)

필요한 것: numpy, tokenizers, onnxruntime(-gpu). torch·laya 는 필요 없다.

Node 판과 같게 맞춘 곳
  - 요청 직렬화: Python json.dumps 가 아니라 JS 쪽 pyJsonDumps (JSON.parse 를 거친 숫자 표기·키 순서)
  - 시퀀스: [CLS] <type> question: instructions [SEP] [MASK] opt0 [MASK] opt1 ... [SEP] state [SEP]
  - 온도: 선택지 수별 → 유형별 → 1, [0.5, 5] 로 자름
  - 반올림: JS Math.round(x * 1e4) / 1e4
"""
import json
import math
import os
import re
from decimal import Decimal
from pathlib import Path

QTYPES = {"choice": 0, "score": 1, "noul": 2}
QTYPE_NAMES = ["choice", "score", "noul"]
TEMP_MIN, TEMP_MAX = 0.5, 5.0
_INDEX_KEY = re.compile(r"^(0|[1-9][0-9]*)$")


# ───────────────────────────── JS 와 같은 직렬화 (sequence.ts pyJsonDumps)
def js_number(v):
    """JS String(Number) 표기. JSON.parse 를 거치면 31.0 은 31 이 된다."""
    v = float(v)
    if v != v or v in (float("inf"), float("-inf")):
        return "null"
    if v == 0:
        return "0"
    if v.is_integer() and abs(v) < 1e21:
        return str(int(v))
    sign = "-" if v < 0 else ""
    t = Decimal(repr(abs(v))).as_tuple()          # repr = 가장 짧은 왕복 표기 (JS 와 같은 자릿수)
    digits = "".join(map(str, t.digits)).rstrip("0") or "0"
    n = len(t.digits) + t.exponent                # 값 = 0.d1d2… × 10^n
    k = len(digits)
    if k <= n <= 21:
        s = digits + "0" * (n - k)
    elif 0 < n <= 21:
        s = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        s = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        s = digits[0] + ("." + digits[1:] if k > 1 else "") + "e" + ("+" if e > 0 else "-") + str(abs(e))
    return sign + s


def js_items(d):
    """Object.entries 순서: 배열 인덱스 같은 키(\"0\", \"12\")가 먼저 숫자 순, 나머지는 넣은 순."""
    idx, rest = [], []
    for k, v in d.items():
        ks = str(k)
        if _INDEX_KEY.match(ks) and int(ks) < 2 ** 32 - 1:
            idx.append((int(ks), ks, v))
        else:
            rest.append((ks, v))
    return [(ks, v) for _, ks, v in sorted(idx, key=lambda x: x[0])] + rest


def _js_str(s):
    return json.dumps(s, ensure_ascii=False)


def py_json_dumps(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return _js_str(v)
    if isinstance(v, (int, float)):
        return js_number(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(py_json_dumps(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join("%s: %s" % (_js_str(k), py_json_dumps(x)) for k, x in js_items(v)) + "}"
    raise TypeError("직렬화할 수 없는 값: %r" % (v,))


def serialize_state(state):
    return state if isinstance(state, str) else py_json_dumps(state)


# ───────────────────────────── 질문 → 내부 형식 · 선택지 (sequence.ts)
def _js_key(c):
    """객체 키가 될 때의 JS 문자열 (1 → \"1\", true → \"true\")."""
    if isinstance(c, bool):
        return "true" if c else "false"
    if isinstance(c, (int, float)):
        return js_number(c)
    return str(c)


def to_internal(q):
    crit = q.get("criteria")
    if q["type"] == "choice" and isinstance(crit, list):
        crit = {_js_key(c): None for c in crit}
    ins = q.get("instructions")
    return {"t": q["type"], "ins": ins if isinstance(ins, str) else py_json_dumps(ins), "crit": crit}


def check_choice_labels(qid, q):
    if q["type"] != "choice" or not isinstance(q.get("criteria"), list):
        return
    seen = {}
    for i, label in enumerate(q["criteria"]):
        if label is None:
            raise ValueError("question %s: choice label %d is null" % (json.dumps(qid), i))
        key = _js_key(label)
        if key in seen:
            raise ValueError("question %s: choice label %d (%s) repeats label %d"
                             % (json.dumps(qid), i, json.dumps(label), seen[key]))
        seen[key] = i


def choice_keys(iq):
    return [k for k, _ in js_items(iq["crit"])]


def render_options(iq):
    if iq["t"] == "choice":
        return [("%s: %s" % (k, v)) if v else k for k, v in js_items(iq["crit"])]
    if iq["t"] == "score":
        return ["level %d: %s" % (i, c) for i, c in enumerate(iq["crit"])]
    c = iq["crit"] or {}
    return ["false: " + (c.get("false") or "no, the statement does not hold"),
            "true: " + (c.get("true") or "yes, the statement holds")]


def build_sequence(encode, ids, state, iq, max_len, head_max_len):
    """rl_common.build_sequence 와 같은 배치. ids = {cls, sep, mask, pad, mask_tok}."""
    def scrub(s):
        return s.replace(ids["mask_tok"], " ")

    opts = render_options(iq)
    head = encode("%s question: %s" % (iq["t"], scrub(iq["ins"])))
    opt_ids = [[ids["mask"]] + encode(" " + scrub(o))[:48] for o in opts]
    budget = head_max_len - sum(len(o) for o in opt_ids)
    if budget < 16:
        per = max(4, (head_max_len - 16) // max(1, len(opt_ids)))
        opt_ids = [o[:per] for o in opt_ids]
        budget = head_max_len - sum(len(o) for o in opt_ids)
    head = head[:max(8, budget)]
    seq = [ids["cls"]] + head + [ids["sep"]]
    markers = []
    for o in opt_ids:
        markers.append(len(seq))
        seq.extend(o)
    seq.append(ids["sep"])
    room = max(0, max_len - len(seq) - 1)
    st_ids = encode(scrub(serialize_state(state)))
    st = st_ids[max(0, len(st_ids) - room):] if isinstance(state, list) else st_ids[:room]
    seq.extend(st)
    seq.append(ids["sep"])
    return seq[:max_len], [m for m in markers if m < max_len]


# ───────────────────────────── 온도 · 확률 (sequence.ts)
def _finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def clamp_temperature(value, fallback=1.0):
    t = value if _finite(value) else fallback
    return min(TEMP_MAX, max(TEMP_MIN, float(t)))


def clamp_temperatures(cfg):
    out = dict(cfg)
    out["temperature"] = [clamp_temperature(t) for t in cfg["temperature"]]
    out["temperature_by_options"] = {k: clamp_temperature(t)
                                     for k, t in (cfg.get("temperature_by_options") or {}).items() if _finite(t)}
    return out


def _size_bucket(k):
    return "2" if k <= 2 else "3-5" if k <= 5 else "6-10" if k <= 10 else "11+"


def temperature_for(cfg, qtype, k):
    b = (cfg.get("temperature_by_options") or {}).get("%s:%s" % (QTYPE_NAMES[qtype], _size_bucket(k)))
    base = cfg["temperature"][qtype] if qtype < len(cfg["temperature"]) else None
    return clamp_temperature(b if _finite(b) else base if _finite(base) else 1.0)


def softmax(z):
    m = max(z)
    e = [math.exp(v - m) for v in z]
    s = sum(e)
    return [v / s for v in e]


def confidence_from_probs(p):
    k = len(p)
    if k < 2:
        return 1.0
    ent = -sum(x * math.log(max(x, 1e-12)) for x in p)
    return 1 - ent / math.log(k)


def round4(x):
    return math.floor(x * 1e4 + 0.5) / 1e4          # JS Math.round (반은 위로)


# ───────────────────────────── 실행기
def load_tokenizer(path):
    """tokenizer.json 적재. Laya 의 tokenizer.json 에는 truncation max_length 48 이 들어 있고 파이썬 tokenizers 는
    그것을 그대로 적용해 상태 문장을 48 토큰에서 자른다. JS 판(@huggingface/tokenizers)·학습 코드는 자르지 않고
    build_sequence 가 길이를 정한다 → 끈다 (2026-11-29, 안 끄면 val 일치율 0.53)."""
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(str(path))
    tok.no_truncation()
    tok.no_padding()
    return tok


PROVIDER_NAMES = {
    "cpu": "CPUExecutionProvider",
    "cuda": "CUDAExecutionProvider",
    "tensorrt": "TensorrtExecutionProvider",
    "dml": "DmlExecutionProvider",
}

# 그래프 최적화 단계 (docs/08). 젯슨 onnxruntime 1.16.1 은 CUDA 에서 'all' 이면 세그폴트가 나서(12-01) 운영은 'off' 로 둔다.
OPT_LEVELS = ("off", "basic", "extended", "all")


def opt_level_name(value=None, env=None):
    """'off'·'basic'·'extended'·'all' 중 하나. value 가 없으면 환경변수 LAYA_ORT_OPT, 그것도 없으면 'all'."""
    if value is None:
        value = (env if env is not None else os.environ).get("LAYA_ORT_OPT", "") or "all"
    v = str(value).strip().lower()
    if v not in OPT_LEVELS:
        raise ValueError("LAYA_ORT_OPT 는 %s 중 하나: %r" % (" · ".join(OPT_LEVELS), value))
    return v


def ort_opt_level(ort, name):
    return {"off": ort.GraphOptimizationLevel.ORT_DISABLE_ALL, "basic": ort.GraphOptimizationLevel.ORT_ENABLE_BASIC,
            "extended": ort.GraphOptimizationLevel.ORT_ENABLE_EXTENDED,
            "all": ort.GraphOptimizationLevel.ORT_ENABLE_ALL}[name]


def trt_profile(max_len, batch=(1, 5, 8), seq_opt=320, opts=(2, 4, 16)):
    """TensorRT 실행 제공자의 입력 모양 범위(min/opt/max). 범위를 주지 않으면 요청마다 길이가 달라 엔진을 다시 만든다.
    batch = 질문 수(우리는 5), seq = 토큰 수(최대 max_len), opts = 선택지 칸 수(최소 2)."""
    def shape(b, s, k):
        return ("input_ids:%dx%d,attention_mask:%dx%d,marker_pos:%dx%d,marker_mask:%dx%d,qtype:%d"
                % (b, s, b, s, b, k, b, k, b))
    return {"trt_profile_min_shapes": shape(batch[0], 8, opts[0]),
            "trt_profile_opt_shapes": shape(batch[1], min(seq_opt, max_len), opts[1]),
            "trt_profile_max_shapes": shape(batch[2], max_len, opts[2])}


def provider_entries(names, max_len=1024, trt_cache=None, trt_workspace_mb=1024):
    """["tensorrt", "cuda", "cpu"] → onnxruntime providers 인자. TensorRT 는 FP16·엔진 캐시·모양 범위를 켠다."""
    out = []
    for n in names:
        full = PROVIDER_NAMES.get(n, n)
        if full == "TensorrtExecutionProvider":
            opt = {"trt_fp16_enable": True, "trt_max_workspace_size": int(trt_workspace_mb) * 2 ** 20}
            if trt_cache:
                Path(trt_cache).mkdir(parents=True, exist_ok=True)
                opt.update({"trt_engine_cache_enable": True, "trt_engine_cache_path": str(trt_cache),
                            "trt_timing_cache_enable": True})
            opt.update(trt_profile(max_len))
            out.append((full, opt))
        else:
            out.append(full)
    return out


class OnnxPredictor:
    """laya.ts Laya.systemOne 과 같은 답. providers 예: ["cuda", "cpu"] · ["tensorrt", "cuda", "cpu"].
    trt_cache: TensorRT 엔진 캐시 폴더 (처음 한 번 엔진을 만드는 데 몇 분 — 다음부터는 캐시에서 바로)."""

    def __init__(self, model_dir, providers=("cuda", "cpu"), threads=None, trt_cache=None, trt_workspace_mb=1024,
                 graph_opt=None):
        import numpy as np
        import onnxruntime as ort

        self.np = np
        d = Path(model_dir)
        self.name = str(d)
        cfg = json.loads((d / "laya_config.json").read_text(encoding="utf-8"))
        self.config = clamp_temperatures(cfg)
        self.tok = load_tokenizer(d / "tokenizer" / "tokenizer.json")

        def tid(t):
            v = self.tok.token_to_id(t)
            if v is None:
                raise RuntimeError("tokenizer 에 %s 없음" % t)
            return v

        self.ids = {"cls": tid("[CLS]"), "sep": tid("[SEP]"), "mask": tid("[MASK]"), "pad": tid("[PAD]"),
                    "mask_tok": "[MASK]"}
        if hasattr(ort, "preload_dlls") and any(p in ("cuda", "tensorrt") for p in providers):
            try:
                ort.preload_dlls()                 # pip 의 nvidia-* CUDA·cuDNN 을 먼저 적재 (ORT ≥ 1.21)
            except Exception:
                pass
        so = ort.SessionOptions()
        self.graph_opt = opt_level_name(graph_opt)
        so.graph_optimization_level = ort_opt_level(ort, self.graph_opt)
        if threads:
            so.intra_op_num_threads = int(threads)
        entries = provider_entries(providers, max_len=self.config["max_len"], trt_cache=trt_cache,
                                   trt_workspace_mb=trt_workspace_mb)
        avail = set(ort.get_available_providers())
        use = [e for e in entries if (e[0] if isinstance(e, tuple) else e) in avail]
        if not use:
            raise RuntimeError("쓸 수 있는 실행 제공자가 없다: 요청 %s · 있음 %s" % (list(providers), sorted(avail)))
        self.session = ort.InferenceSession(str(d / "laya.onnx"), sess_options=so, providers=use)
        self.providers = self.session.get_providers()
        self.requested = [e[0] if isinstance(e, tuple) else e for e in entries]

    def _encode(self, text):
        return self.tok.encode(text, add_special_tokens=False).ids

    def ask(self, state, questions):
        np = self.np
        qids = list(questions.keys())
        if not qids:
            raise ValueError("질문이 하나 이상 필요하다")
        items = []
        for qid in qids:
            qdef = questions[qid]
            check_choice_labels(qid, qdef)
            iq = to_internal(qdef)
            seq, markers = build_sequence(self._encode, self.ids, state, iq,
                                          self.config["max_len"], self.config["head_max_len"])
            if len(markers) != len(render_options(iq)):
                raise ValueError("question %s: options do not fit in head_max_len" % json.dumps(qid))
            items.append((iq, seq, markers, QTYPES[iq["t"]]))

        n = len(items)
        L = max(len(s) for _, s, _, _ in items)
        K = max([2] + [len(m) for _, _, m, _ in items])
        input_ids = np.full((n, L), self.ids["pad"], dtype=np.int64)
        attention = np.zeros((n, L), dtype=np.int64)
        marker_pos = np.zeros((n, K), dtype=np.int64)
        marker_mask = np.zeros((n, K), dtype=bool)
        qtype = np.zeros((n,), dtype=np.int64)
        n_tokens = 0
        for i, (_, seq, markers, qt) in enumerate(items):
            input_ids[i, :len(seq)] = seq
            attention[i, :len(seq)] = 1
            marker_pos[i, :len(markers)] = markers
            marker_mask[i, :len(markers)] = True
            qtype[i] = qt
            n_tokens += len(seq)

        logits, act = self.session.run(["logits", "act_probs"], {
            "input_ids": input_ids, "attention_mask": attention, "marker_pos": marker_pos,
            "marker_mask": marker_mask, "qtype": qtype})
        logits = np.asarray(logits, dtype=np.float32)
        act = np.asarray(act, dtype=np.float32)
        if not np.all(np.isfinite(logits[marker_mask])):
            raise ValueError("logits 에 NaN/Inf (정밀도 문제 가능)")

        answers = {}
        for r, (iq, _, markers, qt) in enumerate(items):
            k = len(markers)
            temp = temperature_for(self.config, qt, k)
            p = softmax([float(v) / temp for v in logits[r, :k]])
            ext = {"act_probability": float(act[r, 0]) if act.shape[1] else 0.0}
            ac = round4(max(p))
            if iq["t"] == "choice":
                keys = choice_keys(iq)
                answers[qids[r]] = {"type": "choice", "choice": keys[p.index(max(p))],
                                    "probabilities": {kk: round4(p[i]) for i, kk in enumerate(keys)},
                                    "confidence": round4(confidence_from_probs(p)), "answer_confidence": ac,
                                    "rl_agent": ext}
            elif iq["t"] == "score":
                answers[qids[r]] = {"type": "score", "score": round4(sum(i * v for i, v in enumerate(p))),
                                    "legend": {str(i): c for i, c in enumerate(iq["crit"])},
                                    "probabilities": {str(i): round4(v) for i, v in enumerate(p)},
                                    "confidence": round4(confidence_from_probs(p)), "answer_confidence": ac,
                                    "rl_agent": ext}
            else:
                answers[qids[r]] = {"type": "noul", "noul": round4(p[1] if len(p) > 1 else 0.0),
                                    "answer_confidence": ac, "rl_agent": ext}
        return {"model": "laya", "answers": answers, "usage": {"input_tokens": n_tokens, "output_tokens": 0}}
