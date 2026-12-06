# api 0.9.27 · 0.9.28 — 범위 안 목표 추종 (운영 반영, 기본 켬)

| 항목 | 값 |
|---|---|
| 기준 | `main` d7c2b98 (api 0.9.26, 운영 중) |
| 패치 | `api-0.9.27_target.patch` = **운영에 올린 것** `git diff d7c2b98 5ee6e69 -- api` (0.9.27 + 0.9.28, sha256 `f75b28e6…d2e8`, +376 / −8) |
| 설계 | [docs/17](../../docs/17_범위안_목표추종_설계와_적용계획.md) |
| 사용자 결정 | "추천안대로 … 서버 패치 초안"(12-07) → "지금 올려 줘" → "온도까지 전부 제어하는걸로 진행해 습도도 마찬가지" → 0.9.28 "지금 올려 줘" |
| 상태 | **✅ 운영 반영** — 0.9.27 main 91d6056 (01:53), 0.9.28 main 5ee6e69 (02:01). 세 스위치 기본 1. 시험 232. 운영 기록 docs/17 §10 |
| 0.9.29 | 배기팬 습도 하한 — `api-0.9.29_fanfloor.patch` (`git diff 5ee6e69 fd2992d -- api`, sha256 `09d09609…3b37`), main fd2992d 12-07 02:27 반영, 시험 238. 되돌리기 `smartcube-api:0.9.28-bak-auto-20261207-022701` 또는 `AUTO_FAN_HUMID_FLOOR=0`. 설계 docs/17 §11 |
| 되돌리기 | 0.9.27: `docker tag smartcube-api:0.9.27-bak-auto-20261207-020040 smartcube-api:2 && cd /data && docker compose up -d --no-build --force-recreate api` · 0.9.26: `smartcube-api:0.9.26-bak-auto-20261207-015246` · 항목만: `AUTO_TARGET_*=0` |

> 아래 §1 ~ §4 는 초안(기본 꺼짐) 때 글. 바뀐 것: 기본 1, 기존 시험은 `tests/__init__.py` 가 스위치 0 으로 시작, 코드 기본값 시험 1 개 추가, 0.9.28 팬 내림 조건(습도 > 목표 + 3 %p 면 유지). |

## 1. 바꾼 파일 (+338 / −8)

| 파일 | 내용 |
|---|---|
| `api/app/autoctl.py` | 스위치 `AUTO_TARGET_LUX` · `AUTO_TARGET_HUMID` · `AUTO_TARGET_TEMP`(기본 0) · 허용폭 환경 변수 · `target_of()` · 팬 · LED · 히터 · 가습 목표 추종 · 범위 안 Laya 건너뛰기 · `/auto` 의 `target` |
| `api/app/crops.py` | 범위마다 `target` 선택(검사), Supabase `<범위>_target` 칸 있으면 읽음 |
| `api/app/main.py` | VERSION 0.9.27 |
| `api/README.md` | 0.9.27 절 |
| `api/tests/test_autoctl_target.py` | 새 시험 18 개 |

## 2. 동작 (스위치를 켠 항목만, 값이 범위 안일 때)

| 스위치 | 장치 | 올림 · 켬 | 내림 · 끔 |
|---|---|---|---|
| `AUTO_TARGET_LUX` | LED | 조도 < 목표 × 0.85 → +5 % (60 초 간격) | 조도 > 목표 × 1.15 → −5 % |
| `AUTO_TARGET_HUMID` | 가습 | 습도 < 목표 − 3 %p | 습도 ≥ 목표 |
| | 배기팬 | 습도 > 목표 + 3 %p (온도 ≥ 최저 + 1 ℃) | 습도 ≤ 목표 |
| `AUTO_TARGET_TEMP` | 히터 | 온도 < 목표 − 1 ℃ | 온도 ≥ 목표 (≤ 상한 − 1 ℃) |
| | 배기팬 | 온도 > 목표 + 1 ℃ | 온도 < 목표 − 1 ℃ (온도 우선) · 온도 ≤ 목표 |

목표 = 작물표 `target`, 없으면 중간값. 범위 밖 규칙 · 강제 한도 · 최소 유지가 먼저. 켠 항목은 범위 안에서 Laya 답을 쓰지 않는다(r3 · r5 는 범위 끝 규칙을 배움 — 다시 학습 없이 쓰려고). 허용폭: `AUTO_TARGET_TEMP_BAND`(1) · `AUTO_TARGET_HUM_BAND`(3) · `AUTO_TARGET_LUX_BAND`(0.15) · `AUTO_TARGET_LED_HOLD_SECONDS`(60).

## 3. 적용 · 켜기 · 되돌리기

```bash
git apply --check api-0.9.27_target.patch && git apply api-0.9.27_target.patch     # main d7c2b98 위
cd api && python -m unittest discover -s tests -t .                                # 231 개 OK
```

- 운영 반영 = `main` push → 자동 반영(naver-deploy: 이미지 안 시험 → 백업 태그 → 교체 → `/health` 확인 → 실패 시 되돌림). 스위치가 모두 0 이라 반영만으로는 동작이 바뀌지 않는다.
- 켜기(서버 담당, compose 환경 변수 → api 재시작): 조도 → 습도 → 온도 순서로 하루씩 (docs/17 §5). 온도는 작물표 온도 목표를 먼저 정한다(docs/17 R1).
- 끄기: 그 스위치를 0. 되돌리기: `docker tag smartcube-api:0.9.26-bak-auto-<시각> smartcube-api:2 && cd /data && docker compose up -d --no-build --force-recreate api`.

## 4. 확인한 것 / 못 한 것

| 확인한 것 | 못 한 것 |
|---|---|
| 깨끗한 d7c2b98 사본에 `git apply` → 시험 231 개 통과 (Python 3.11 scratch venv) | 운영 큐브에서의 동작 |
| 스위치 모두 0 → 기존 시험 213 개 그대로 통과 (= 0.9.26) | Supabase `crops` 에 `_target` 칸 추가 (필요할 때 서버 담당) |
| 범위 밖에서는 Laya · 범위 끝 규칙 그대로 (시험) | 온도 목표 도달 가능성 · LED 최대 조도 |
