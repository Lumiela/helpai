#ifndef CONFIG_H
#define CONFIG_H

// 설정 보드(ESP32-CAM) 펌웨어 상수 — 계획서 edgeserver-JS/2026-11-16_설정보드장치등록_계획서 §2·§6·§7.
// 보드마다 다른 값(시리얼·서버 주소)은 secrets.h 에 둔다.

#define FW_VERSION "setup-board-0.1.7"   // 0.1.7: 등록할 때 현장 와이파이 이름·비밀번호도 서버에 보냄 — 서버가 젯슨 엣지 서버에 넘긴다(2026-12-02 사용자 결정). 0.1.6: 전원이 켜지면 주변 공장 상태 플러그(하나만 보일 때)에 집 와이파이·브로커를 넣음(2026-11-30). 0.1.5: 짧은 부팅 4번이면 설정값 지우기(플러그 버튼 5번 신호, 2026-11-30). 0.1.4: AP 를 연 설정 모드에서도 원격 업로드(2026-11-19). 0.1.3: LAN 원격 업로드(2026-11-19). 0.1.2: 저장된 설정값의 시리얼이 다르면 버림(2026-11-18). 0.1.1: 캡티브 창 대신 QR 을 입구로(2026-11-16)

// ── LAN 원격 업로드(ArduinoOTA, 코어 내장) — 2026-11-19 사용자 지시 "셋업보드도 원격 업데이트 되게" ──
//   큐브 제어기·카메라와 같은 방식: 같은 Wi-Fi 의 아두이노 IDE 네트워크 포트("cube-<SN> at <IP>")로 올린다.
//   비밀번호 = secrets.h OTA_PASSWORD(메인 보드와 같은 값, 사용자 결정). 자리표시자면 켜지지 않는다.
//   켜는 때(0.1.4, 사용자 결정 "AP에서도 되게"): AP 를 연 설정 모드(PC 를 <큐브>-AP 에 붙여 192.168.4.1)와
//   집 와이파이에 붙은 동작 모드. 10분 초과 뒤 꺼짐 모드는 와이파이가 꺼져 있어 안 된다. (0.1.3 은 동작 모드만)
//   ★ 보드 메뉴 Partition Scheme = "Minimal SPIFFS (1.9MB APP with OTA/128KB SPIFFS)" (카메라와 같음).
//     지금까지 빌드한 Huge APP 에는 원격 업로드 칸이 없어서, 분할을 바꾼 뒤 첫 한 번은 USB 로 올려야 한다.
#define ENABLE_LAN_OTA 1
#define OTA_PORT 3232
#define OTA_HOSTNAME_PREFIX "cube-"

// ── 짧은 부팅으로 설정값 지우기 (0.1.5, 2026-11-30) ──
//   사용자: "플러그에 있는 버튼을 2초 안에 3번 누르면 ap 보드가 초기화되게" → 신호는 전원으로, "2초에 5번으로 변경".
//   이 보드는 큐브 전원 플러그를 거쳐 전기를 받는다(사용자). 플러그 스크립트(helpai-estop v4)가 버튼 5번을 알아채면
//   전원을 2.5초 끊고 2초 켜기를 4번 한 뒤 켠 채로 둔다. 이 보드는 켜질 때마다 횟수를 NVS(이름공간 qboot)에 더하고,
//   QUICK_BOOT_SHORT_MS 동안 켜져 있으면 0 으로 되돌린다. 짧은 부팅이 QUICK_BOOT_RESET 번 이어지면 설정값을 지운다
//   (대시보드 지우기 명령과 같은 결과 — 다음 부팅에 AP). 공유기를 바꿔 서버에 못 붙을 때 USB 없이 되돌리는 길.
//   0 이면 끈다.
#define QUICK_BOOT_RESET 4
#define QUICK_BOOT_SHORT_MS 6000UL

// ── 플러그 첫 설정 (0.1.6, 2026-11-30) ──
//   사용자: 플러그 첫 설정은 "설정 보드로", 고르기 = "하나만 보이면 자동", 시작 = "전원이 켜지면 바로", 대시보드 버튼 = 둘 다.
//   저장된 설정값으로 동작하는 동안, 전원이 켜진 뒤(짧은 부팅 창 QUICK_BOOT_SHORT_MS 가 지난 뒤)·첫 등록 직후·서버 명령
//   (notify/plug_setup, 대시보드 '플러그 추가') 때 한 번 훑는다. 열린 와이파이 중 이름이 PLUG_AP_PREFIX 로 시작하는 것이
//   딱 하나일 때만 붙어서, 공장 상태(기기 암호 없음 + 와이파이 설정 비어 있음)인지 읽어 보고 맞으면
//   Matter 끄기 → 브로커(MQTT) → 집 와이파이 → 재부팅 만 넣는다. 나머지(스크립트·암호·스위치·AP 끄기)는 네이버 plug-agent 가
//   플러그가 브로커에 붙은 뒤 MQTT 로 넣는다. 결과는 device/<앱>/<SN>/plug_setup 으로 알린다.
//   훑고 설정하는 동안(최대 약 40초) 집 와이파이·브로커에서 떨어진다. 0 이면 끈다.
#define PLUG_SETUP 1
#define PLUG_AP_PREFIX "ShellyPlugMG3-"
#define PLUG_ID_PREFIX "shellyplugmg3-"      // Shelly.GetDeviceInfo 의 id 앞부분(기종 확인)
#define PLUG_SCAN_MS_PER_CHAN 300
#define PLUG_JOIN_TIMEOUT_MS 15000UL
#define PLUG_HTTP_TIMEOUT_MS 6000

// 등록 제한 시간: 와이파이 이름·비밀번호·등록 코드를 넣은 뒤 이 시간 안에 등록이 끝나지 않으면
// AP 를 끄고 입력값을 버린다(§7 5-6). 전원을 다시 넣으면 설정값이 없으므로 AP 가 다시 켜진다.
#define PROVISION_TIMEOUT_MS (10UL * 60UL * 1000UL)

// 서버의 AP 정지 명령을 받은 뒤 AP 를 끄기까지 — 휴대폰 설정 페이지가 '등록 완료'를 읽을 시간
#define DONE_NOTICE_MS 5000UL

// 집 와이파이 접속 한 번을 기다리는 시간
#define WIFI_JOIN_TIMEOUT_MS 20000UL

// 등록이 끝난 뒤 저장된 와이파이·브로커에 붙지 못할 때: 설정은 그대로 두고 재시도 간격을 2배씩 늘린다(§7 5-7)
#define RETRY_MIN_MS 5000UL
#define RETRY_MAX_MS (10UL * 60UL * 1000UL)

// 등록 대기 중(AP 열림) MQTT 재시도 간격 — 10분 창 안이라 고정 간격
#define PROVISION_MQTT_RETRY_MS 5000UL

#define HTTP_TIMEOUT_MS 15000
#define MQTT_KEEPALIVE_S 60
#define MQTT_SOCKET_S 15
#define MQTT_BUF 512

// 이 시각(epoch 초)보다 앞이면 시계가 아직 안 잡힌 것 — TLS 인증서 검사 전에 기다린다
#define TIME_OK_EPOCH 1700000000UL
#define TIME_WAIT_MS 15000UL

#endif
