# api/crop_monitor — 칸·높이 설정 계산 코드 (복사본)

api(`app/cellcalib.py`)가 대시보드 "칸 · 높이 설정" 페이지의 계산(밝기로 구멍 찾기, AI 다듬기, 체커보드 높이 보정)에 쓰는 팀원 코드의 복사본입니다.
api 이미지는 `api` 폴더만으로 빌드되므로 저장소의 `crop_monitor/` 를 바로 쓰지 못해 여기에 복사했습니다(2026-12-03, 사용자 "계산은 api 가 해").

| 위치 | 출처 (main 커밋 `cab16ce` 의 `crop_monitor/`) |
|---|---|
| `src/crop_monitor/` | `src/crop_monitor/` 그대로. api 가 쓰는 곳은 `calc/`(파일을 읽고 쓰지 않는 계산)와 Gemini 대역 `anthropic_gemini.py`·`gemini.py` |
| `scripts/height/stereo_calibrate.py` | 같은 곳. `calc.calib` 이 임시 폴더 안에서 하위 프로세스로 실행 |
| `scripts/height/collect_pairs.py` | 같은 곳. 동시 촬영 쌍의 왼쪽 판정·체커보드 검사 함수만 씀 |
| `config/crops.yaml`, `config/rose/*` | 같은 곳 |

- 팀원 코드는 고치지 않았습니다. api 쪽에서 다르게 하는 것은 `app/cellcalib.py` 에만 있습니다.
  - 구멍 위치·식물 표·높이 계산 켜기·높이 보정(지금 값·이력)은 이 폴더의 설정 파일이 아니라 **Supabase(큐브별)** 가 정본입니다. `config/` 에서는 계산 기준값(`holes_auto`·`holes_vlm`·`presence`·`radius_ratio`)과 스테레오 좌우만 읽힙니다.
  - 동시 촬영 사진은 HTTP 대신 이 서버의 사진 폴더(`/data/snapshots`)에서 읽고 `calc.calib` 에 바이트로 넘깁니다.
  - AI 다듬기는 Gemini 대역(`anthropic_gemini.Anthropic`)을 팀원 `client_ask` 로 감싸 `calc.holes.refine_holes` 에 넘깁니다(모델 `CELLCALIB_GEMINI_MODEL`, 기본 `gemini-4-hydrogen`). 서버에는 Claude 키가 없습니다.
- 필요한 패키지: numpy, opencv-python-headless, PyYAML(`api/requirements.txt`). `import crop_monitor` 는 langgraph 를 불러오지 않습니다(팀원 `calc` 설명).
- 팀원 계산 코드가 바뀌면 같은 방식으로 다시 복사합니다.
