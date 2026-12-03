# -*- coding: utf-8 -*-
"""
r4 실데이터 내보내기 (docs/11 C1) — 서버 InfluxDB 를 SSH 로 **읽기만** 해서 replay 용 1 분 wide CSV 를 만든다.

  python scripts/export_r4.py --ssh <사용자@서버> --start 2026-11-03 --stop 2026-12-04 \
      --out data/raw/r4_cube001_1103_1203.csv [--zone-config configs/replay_r4.yaml]

  · 서버의 influxdb 컨테이너 안 `influx query`(컨테이너에 설정된 읽기 권한)로 조회한다. 토큰을 이 PC 로 옮기지 않는다.
  · 열은 zone 매핑 그대로(influx_export 와 같은 집계: 센서 평균, led·fan 마지막 값, pump 최댓값) +
    개별 조도계(zone.sensors.lux_sensors)는 **오류값(≥ 54,000)을 뺀 1 분 평균**과 '<열>_err' = 그 분의 오류값 수.
    펌웨어 lux 는 오류값이 섞인 평균 그대로 둔다(실제로 큐브·autoctl 이 본 값).
  · 서버·큐브에 쓰는 것은 없다.
"""
import argparse
import csv
import gzip
import io
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml                                                    # noqa: E402
from helpai_decide.influx_export import columns_of, flux_queries, parse_time   # noqa: E402

LUX_ERR = 54000.0
FLUX_LUX = '''
from(bucket: "{bucket}")
  |> range(start: {start}, stop: {stop})
  |> filter(fn: (r) => r._measurement == "mqtt" and r.kind == "data")
  |> filter(fn: (r) => contains(value: r.cube, set: [{cubes}]))
  |> filter(fn: (r) => contains(value: r._field, set: [{fields}]))
  |> filter(fn: (r) => r._value {op} {err})
  |> aggregateWindow(every: 1m, fn: {fn}, createEmpty: false)
  |> keep(columns: ["_time", "cube", "_field", "_value"])
'''


def run_flux(ssh, flux, container="influxdb", ssh_bin="ssh"):
    cmd = [ssh_bin, "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", ssh,
           "docker exec -i %s influx query --raw -f /dev/stdin | gzip -c" % container]
    r = subprocess.run(cmd, input=flux.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=900)
    if r.returncode != 0:
        raise SystemExit("조회 실패: %s" % r.stderr.decode(errors="replace")[:300])
    return gzip.decompress(r.stdout).decode("utf-8")


def parse_raw(text):
    """influx --raw (annotated CSV, 표마다 머리줄) → (time, cube, field, value) 들."""
    head = None
    for row in csv.reader(io.StringIO(text)):
        if not row or (row[0].startswith("#")):
            head = None if not row else head
            continue
        if "_time" in row and "_field" in row:
            head = {k: i for i, k in enumerate(row)}
            continue
        if head is None:
            continue
        try:
            yield row[head["_time"]], row[head["cube"]], row[head["_field"]], float(row[head["_value"]])
        except (ValueError, IndexError, KeyError):
            continue


def minute_key(ts):
    # '2026-11-03T15:01:00Z' → '2026-11-03T15:01:00+00:00' (replay 형식)
    return ts.replace("Z", "+00:00")[:19] + "+00:00"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--ssh", required=True, help="서버 SSH 대상 (예: user@host). 키 인증만(BatchMode)")
    ap.add_argument("--start", required=True)
    ap.add_argument("--stop", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--zone-config", default=str(ROOT / "configs" / "replay_r4.yaml"))
    ap.add_argument("--ssh-bin", default="ssh", help="ssh 실행 파일 (Windows: C:/Windows/System32/OpenSSH/ssh.exe)")
    ap.add_argument("--bucket", default="sensors")
    ap.add_argument("--chunk-days", type=int, default=4)
    a = ap.parse_args(argv)
    zone = yaml.safe_load(open(a.zone_config, encoding="utf-8"))["zone"]
    cols = columns_of(zone)
    lux_cols = list((zone.get("sensors") or {}).get("lux_sensors") or [])
    base_cols = [c for c in cols if c not in lux_cols]
    cubes = sorted({c.split(".", 1)[0] for c in cols})
    q = lambda xs: ", ".join('"%s"' % x for x in xs)
    rows = {}
    t0, stop = parse_time(a.start), parse_time(a.stop)
    while t0 < stop:
        t1 = min(stop, t0 + timedelta(days=a.chunk_days))
        fluxes = [f for _, f in flux_queries(a.bucket, t0.isoformat(), t1.isoformat(), cubes,
                                             sorted({c.split(".", 1)[1] for c in base_cols}))]
        if lux_cols:
            lf = sorted({c.split(".", 1)[1] for c in lux_cols})
            fluxes.append(FLUX_LUX.format(bucket=a.bucket, start=t0.isoformat(), stop=t1.isoformat(), cubes=q(cubes),
                                          fields=q(lf), op="<", err=LUX_ERR, fn="mean"))
            fluxes.append(FLUX_LUX.format(bucket=a.bucket, start=t0.isoformat(), stop=t1.isoformat(), cubes=q(cubes),
                                          fields=q(lf), op=">=", err=LUX_ERR, fn="count"))
        for i, flux in enumerate(fluxes):
            err = lux_cols and i == len(fluxes) - 1
            n = 0
            for ts, cube, field, val in parse_raw(run_flux(a.ssh, flux, ssh_bin=a.ssh_bin)):
                key = "%s.%s%s" % (cube, field, "_err" if err else "")
                rows.setdefault(minute_key(ts), {})[key] = val
                n += 1
        print("  %s ~ %s : 누적 %d 분" % (t0.date(), t1.date(), len(rows)), flush=True)
        t0 = t1
    out_cols = base_cols + [x for c in lux_cols for x in (c, c + "_err")]
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time"] + out_cols)
        for ts in sorted(rows):
            r = rows[ts]
            w.writerow([ts] + ["" if r.get(c) is None else ("%d" % r[c] if c.endswith("_err") else "%.4f" % r[c])
                               for c in out_cols])
    print("완료: %s (%d 분, 열 %d)" % (a.out, len(rows), len(out_cols)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
