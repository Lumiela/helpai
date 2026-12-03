# 칸 · 높이 설정 api (0.9.17, 2026-12-03)

대시보드 개발자 메뉴 "칸 · 높이 설정"(`frontend/src/desk/CellEditorPage.tsx` · `HeightCalibPanel.tsx`)이 부를 서버 경로입니다.
값은 api 가 Supabase 에 큐브별로 저장합니다(표 `cube_cell_settings` · `cube_cell_settings_history` · `stereo_calibrations`).
코드: `api/app/cellcalib.py`, 계산은 `api/crop_monitor`(팀원 `crop_monitor.calc` 복사본).

## 부르는 법

- 화면에서는 다른 기능과 같이 `backend.ts` 의 `request()` 로 부르면 됩니다. 경로는 인스턴스 기준 `/cubes/<큐브>/cells…` (실제 주소 `/i/<iid>/api/cubes/<큐브>/cells…`).
- 조회는 읽기 권한, 저장 · 계산은 소유자 권한(다른 기능과 같은 규칙). 로그인을 켠 서버에서는 지금처럼 토큰이 붙습니다.
- 오류: `400` 값이 틀림(이유가 `detail` 에), `404` 없음, `409` 다른 곳에서 먼저 바뀜 · 같은 작업이 실행 중, `503` 서버 설정 없음(Supabase · Gemini 키).
- 카메라 이름: `CL` = `<큐브>-C1`, `CR` = `<큐브>-C2` (페이지의 `camPhoto` 와 같음).
- 오래 걸리는 계산(자동 찾기 · AI 다듬기 · 보정 계산)은 **작업**으로 돌아갑니다. 시작하면 `{id, status: "running"}` 이 오고, `GET …/cells/jobs/<id>` 를 1~2초마다 불러 `status` 가 `done` 이면 `result`, `error` 면 `error` 를 씁니다. 작업은 서버 메모리에만 있어서 api 가 다시 켜지면 사라집니다(보정 결과는 이미 Supabase 에 저장됨).

## 칸 설정 탭

| 화면 | 경로 | 보내는 값 | 받는 값 |
|---|---|---|---|
| 처음 열 때 | `GET /cubes/<큐브>/cells` | - | `{sn, rows, cols, cells, cameras{CL,CR}, holes{CL{R1C1:[x,y]…},CR{…}}, plants[["X","O"…]…], height_enabled, calib_id, version, updated_at, updated_by}` · 아직 없으면 404 |
| 구멍 위치 저장 | `PUT /cubes/<큐브>/cells` | `{version, holes: {CL?: {…12칸}, CR?: {…}}, note?}` | `{settings(위와 같음), changed: ["holes:CL", …]}` |
| 식물 위치 표 저장 | 같음 | `{version, plants: [[…]]}` | 같음 (`changed` 에 `plants`) |
| 높이 모듈 스위치 | 같음 | `{version, height_enabled: true}` | 같음 (`changed` 에 `height`) |
| 밝기로 자동 찾기 | `POST /cubes/<큐브>/cells/autofit` | `{cam: "CL", photo?: {date, file}, holes?: {…지금 화면의 구멍}}` | 작업 → `result: {cam, holes, ok, score, reason, shift_ratio, photo}` |
| AI로 다듬기 | `POST /cubes/<큐브>/cells/refine` | `{cam, photo?, holes?, confirm_cost: true}` | 작업 → `result: {cam, holes, picks, hints, usage, photo}` |
| (저장 이력) | `GET /cubes/<큐브>/cells/history?limit=50` | - | `{history: [{version, changed, before, after, note, saved_at, saved_by}]}` |

- `version` 은 처음 읽은 값을 그대로 보냅니다. 그 사이 다른 곳에서 저장했으면 409 → 다시 읽고 고쳐 저장하라고 안내하면 됩니다. 저장하면 응답의 `settings.version` 을 다음 저장에 씁니다.
- 구멍 위치는 사진 크기 대비 정규화 좌표 `[x, y]`, 한 카메라에 12칸(`R1C1`~`R3C4`)을 빠짐없이 보냅니다. 좌표 범위 -0.5~1.5(사진 밖 구멍 허용). 소수 5자리까지 저장.
- 바뀐 것이 없으면 저장하지 않고 `changed: []` 로 돌아옵니다(버전 그대로).
- 자동 찾기 · AI 다듬기는 **저장하지 않습니다.** 결과 `holes` 를 화면에 보여 주고, 저장 버튼으로 `PUT` 합니다.
- `photo` 는 화면에 보이는 사진(`getSnapshots` 의 `date` · `file`)을 넘기면 같은 사진으로 계산합니다. 빼면 그 카메라의 최신 사진.
- AI 다듬기는 요금이 듭니다(카메라마다 요청 3번, 서버는 Gemini). `confirm_cost: true` 가 없으면 400.

## 높이 보정 탭

| 화면 | 경로 | 보내는 값 | 받는 값 |
|---|---|---|---|
| 지금 보정 · 이력 | `GET /cubes/<큐브>/cells/calib` | - | `{current, version, history: [{id, source, baseline_mm, rect_dy_median_px, note, created, pairs_used, method, current, created_by}]}` (새로운 순) |
| ZIP 올리기 | `POST /cubes/<큐브>/cells/calib/uploads` | 본문 = ZIP 파일 그대로(최대 300MB) | `{upload, bytes}` — 1시간 안에 계산에 씀 |
| 보정 계산하기 | `POST /cubes/<큐브>/cells/calib/jobs` | 아래 | 작업 → 아래 `result` |
| 확인 그림 | `GET /cubes/<큐브>/cells/calib/<id>/rectified.jpg` | - | JPEG (`getSnapshotBlob` 처럼 blob 으로) |
| 이 보정 적용 · 이 보정 쓰기(되돌리기) | `POST /cubes/<큐브>/cells/calib/apply` | `{id}` | `GET …/calib` 과 같은 값 + `changed` |

보정 계산하기 보내는 값:

```json
{"source": "camera", "since": "2026-12-03T10:00",          // 큐브 카메라: 이 시각(한국 시간) 이후 동시 촬영 사진
 "source": "zip", "upload": "<uploads 의 upload>",           // 또는 ZIP
 "square_mm": 24.2, "board": "9x6", "keep_intrinsics": true,
 "fit": "tape", "tape_cm": 58}                                // 줄자 | "base" + base_mm | "photo"(사진 그대로)
```

`result`:

```json
{"ok": true, "reason": "성공", "id": "20261203T101501_A",          // 실패면 ok false, reason 에 이유(화면에 그대로)
 "saved": ["20261203T101500_A", "20261203T101501_A"],            // 이력에 새로 들어간 것(줄자 맞춤은 1차 계산이 앞에)
 "summary": {"rect_dy_median_px": 0.07, "baseline_mm": 36.5, "pairs_used": 21, "fx_left": 604.1, "stereo_rms_px": 0.18},
 "info": {"baseline_photo_mm": 35.0, "floor_cm_photo": 55.6, "baseline_mm": 36.5},   // 줄자 맞춤일 때만
 "dist": [["쌍 이름", 41.2], …], "floor_cm": 58.0,                 // 쌍마다 보드까지 cm, 가장 먼 값 = 바닥
 "rectified": true, "seconds": 74.2, "applied": false}
```

- 페이지의 `CalibSample` 로 옮기면: `image` = 확인 그림 주소, `seconds`, `row` = `{id, source: "A", baseline: summary.baseline_mm, dy: summary.rect_dy_median_px, note}`, `photoBaseline` = `info.baseline_photo_mm`(줄자가 아니면 `summary.baseline_mm`), `pairs` = `summary.pairs_used`, `focal` = `summary.fx_left`, `floorCm` = `floor_cm`, `boards` = `dist` 의 cm, `extra` = 계산 뒤 `GET …/calib` 의 새 줄.
- 계산 결과는 **적용 전까지 지금 보정을 바꾸지 않습니다.** 적용 · 되돌리기는 `apply` 에 이력의 `id` 를 보냅니다.
- "큐브 카메라" 는 카메라 점검 페이지의 **동시 촬영**(`snapshot-pair`)으로 찍힌 사진만 씁니다. 체커보드가 두 사진 모두에 잡힌 쌍이 6개 이상 있어야 합니다.
- 렌즈 값 고정(`keep_intrinsics`)은 지금 보정이 있어야 합니다(없으면 실패 이유로 알려 줌).

## crop_monitor 쪽

`run.py --from-api` 로 서버 사진을 쓸 때 같은 큐브의 구멍 위치 · 식물 표 · 높이 계산 켜기 · 지금 보정을 이 api 에서 받아 씁니다(`crop_monitor/src/crop_monitor/cube_settings.py`). 받지 못하면 설정 파일을 씁니다. 이 PC 사진(`--CL/--CR`)은 설정 파일 그대로.
