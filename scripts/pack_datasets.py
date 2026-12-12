"""data/ 의 데이터셋 · 원천 · 운영 기록을 datasets/ 에 gzip 으로 묶고 MANIFEST.json · SHA256SUMS 를 다시 쓴다.

  python scripts/pack_datasets.py [저장소 폴더]        # 기본 = 이 파일의 위 폴더

- gzip -9, mtime=0, 파일 이름 없음 → 같은 입력이면 같은 바이트. 원본이 이미 .gz 면 그대로 복사(stored=copy).
- 목록을 통째로 다시 쓰므로 data/ 에 원본이 모두 있어야 한다. 지금 목록에 있는 원본이 data/ 에 없으면
  아무것도 쓰지 않고 멈춘다(datasets/README.md '풀기' 로 먼저 푼다).
"""
import gzip
import hashlib
import json
import shutil
import sys
from pathlib import Path

REPO = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
# (data/ 아래 폴더, datasets/ 아래 폴더, MANIFEST 의 revision, 파일 모양)
MAP = [("trial", "trial", "trial", "*.jsonl"),
       ("dataset", "2026-11-28_r1", "2026-11-28_r1", "*.jsonl"),
       ("dataset_r2", "2026-11-29_r2", "2026-11-29_r2", "*.jsonl"),
       ("dataset_r3", "2026-11-30_r3", "2026-11-30_r3", "*.jsonl"),
       ("dataset_r4", "2026-12-03_r4", "2026-12-03_r4", "*.jsonl"),
       ("dataset_r4b", "2026-12-03_r4b", "2026-12-03_r4b", "*.jsonl"),
       ("dataset_r5", "2026-12-04_r5", "2026-12-04_r5", "*.jsonl"),
       ("dataset_r6", "2026-12-07_r6", "2026-12-07_r6", "*.jsonl"),
       ("raw", "raw", "raw", "*.*"),
       ("hw", "hw", "hw", "*.*"),
       ("shadow/naver", "shadow/naver", "shadow", "*.jsonl"),
       ("jetson", "jetson", "jetson", "*.log")]


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    out_root = REPO / "datasets"
    manifest = out_root / "MANIFEST.json"
    jobs = [(f, "data/%s/%s" % (src, f.name), dst, rev)
            for src, dst, rev, pat in MAP for f in sorted((REPO / "data" / src).glob(pat)) if f.is_file()]
    if manifest.exists():
        have = {j[1] for j in jobs}
        missing = [r["source"] for r in json.loads(manifest.read_text(encoding="utf-8")) if r["source"] not in have]
        if missing:
            sys.exit("목록에 있는 원본이 data/ 에 없다 — 먼저 푼다: %s" % ", ".join(missing))
    rows = []
    for f, source, dst, rev in jobs:
        d = out_root / dst
        d.mkdir(parents=True, exist_ok=True)
        raw = f.read_bytes()
        if f.suffix == ".gz":
            g, stored, gz, lines = d / f.name, "copy", raw, gzip.decompress(raw).count(b"\n")
        else:
            g, stored, gz, lines = d / (f.name + ".gz"), "gzip", None, raw.count(b"\n")
            with g.open("wb") as fo, gzip.GzipFile(filename="", mode="wb", fileobj=fo, compresslevel=9, mtime=0) as go:
                go.write(raw)
            gz = g.read_bytes()
        if stored == "copy":
            g.write_bytes(raw)
        rows.append({"revision": rev, "source": source, "file": "%s/%s" % (dst, g.name), "lines": lines,
                     "bytes": len(raw), "sha256": sha(raw), "gz_bytes": len(gz), "gz_sha256": sha(gz), "stored": stored})
        print(rev, f.name, lines, len(raw), len(gz), flush=True)
    for src, dst, _, _ in MAP:
        info = REPO / "data" / src / "dataset_info.json"
        if info.exists():
            shutil.copyfile(info, out_root / dst / "dataset_info.json")
    manifest.write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    (out_root / "SHA256SUMS").write_text("".join("%s  %s\n" % (r["sha256"], r["source"]) for r in rows),
                                         encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
