/*
 * comm.cpp — smartcube_esp32.ino 의 네트워크·프레임 부분을 옮긴 것. 바뀐 점:
 *
 *  1) 전역이던 상태를 namespace comm 안으로. 출력 적용은 콜백으로 분리했습니다.
 *     제어 프레임의 검증(프레임·필드·세션·순번)은 여기서 끝내고, 어떤 출력을 어떻게
 *     바꿀지는 .ino 가 정합니다(팀 통합본의 "명령 디스패치는 .ino" 구조 유지).
 *  2) 발행이 printf 형식(publishf)입니다. 팀 통합본이 connector.publishJSON(topic, fmt, …)
 *     로 쓰던 호출 모양을 그대로 살리기 위해서입니다.
 *  3) 토픽 뿌리가 secrets.h 의 DEVICE_NAME/DEVICE_SN 에서 나옵니다(팀 규약).
 *  4) notify/public(젯슨 api) 과 notify/request(팀 서버) 를 둘 다 "지금 텔레메트리" 로 받습니다.
 *
 *  5) (2026-11-18) 와이파이·브로커 계정을 secrets.h 대신 설정 보드에서 받아 NVS 에 저장합니다(comm.h 머리말).
 *     저장된 와이파이 재시도 = 5초부터 2배씩 최대 10분, 설정 보드 찾기 = 10초마다(사용자 결정).
 *     notify/erase 를 받으면 설정값을 지우고 다시 시작합니다(대시보드 '연결 초기화').
 *     이 파일은 큐브 제어기(esp32_devkit_node_v2_prov)와 카메라(cam-api-0.7.1-captime-prov)가 똑같이 씁니다.
 *  6) (2026-11-18, 제어기 1.8.1 · 카메라 0.7.1-captime-prov2) 설정값과 함께 시리얼을 저장하고, 부팅 때 secrets.h 의
 *     DEVICE_SN 과 다르면 저장된 값을 버립니다(펌웨어를 다른 시리얼로 다시 올려도 이전 인스턴스 계정이 남지 않게).
 *  7) (2026-11-30, 제어기 1.8.3 · 카메라 0.7.1-captime-prov3, 사용자 "다른 보드가 와이파이 연결이 안되면 ap 보드의 신호를
 *     찾게") 저장된 와이파이에 한 번이라도 못 붙으면, 재시도 사이사이 15초마다 같은 큐브 설정 보드 AP(<큐브>-AP)를
 *     기다리지 않고 훑습니다. 보이면 붙어 /settings 를 받고, 인스턴스 ID·브로커 비밀번호가 저장된 값과 같을 때만
 *     와이파이 이름·비밀번호를 새 값으로 바꿔 그 와이파이로 붙습니다(다르면 받지 않고 10분 쉼). 설정 보드가 등록 전(409)이면
 *     최대 12분 기다립니다. 설정 보드는 설정값이 없을 때만 AP 를 열므로 공유기가 잠깐 꺼진 때는 찾아지지 않습니다.
 *     붙어 있는 동안 기준 시각을 새로 맞춰, 오래 붙어 있다 끊겨도 저장된 와이파이 재시도가 미뤄지지 않게 했습니다.
 *
 * 건드리지 않은 것: 프레임 규격, 세션·순번 규칙, 시계가 잡히기 전 TLS 접속 보류,
 * 파서(우노판에서 g++ 로 14가지 입력 통과).
 */

#include "comm.h"
#include "config.h"
#include "secrets.h"
#include "certs.h"

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <esp_random.h>
#include <time.h>
#include <stdarg.h>

// ── 설정값 받기 상수 (config.h 에서 바꿀 수 있게 기본값만 둔다) ─────────
#ifndef PROV_FIND_MS
#define PROV_FIND_MS          10000UL                   // 설정 보드 찾기 간격 (사용자 결정 10초)
#endif
#ifndef PROV_JOIN_TIMEOUT_MS
#define PROV_JOIN_TIMEOUT_MS  8000UL                    // 설정 보드 AP 접속 대기(찾기 간격보다 짧게)
#endif
#ifndef PROV_HTTP_TIMEOUT_MS
#define PROV_HTTP_TIMEOUT_MS  5000                      // /settings 응답 대기
#endif
#ifndef WIFI_RETRY_MIN_MS
#define WIFI_RETRY_MIN_MS     5000UL                    // 저장된 와이파이 재시도 처음 간격 (설정 보드와 같은 값)
#endif
#ifndef WIFI_RETRY_MAX_MS
#define WIFI_RETRY_MAX_MS     (10UL * 60UL * 1000UL)    // 최대 10분 (사용자 결정)
#endif
#ifndef WIFI_JOIN_TIMEOUT_MS
#define WIFI_JOIN_TIMEOUT_MS  20000UL                   // 한 번 접속 시도의 대기 (설정 보드와 같은 값)
#endif
#ifndef ERASE_RESTART_DELAY_MS
#define ERASE_RESTART_DELAY_MS 500UL                    // 지우기 명령 뒤 다시 시작까지
#endif
// 2026-11-30 사용자 "다른 보드가 와이파이 연결이 안되면 ap 보드의 신호를 찾게": 저장된 와이파이에 못 붙는 동안
// 같은 큐브 설정 보드 AP 를 찾아 새 와이파이 값을 받는다(공유기를 바꾼 뒤 설정 보드만 다시 등록했을 때)
#ifndef PROV_RESCUE_CHECK_MS
#define PROV_RESCUE_CHECK_MS  15000UL                   // 못 붙는 동안 설정 보드 AP 를 훑는 간격(재시도 간격과 따로)
#endif
#ifndef PROV_RESCUE_MAX_MS
#define PROV_RESCUE_MAX_MS    (12UL * 60UL * 1000UL)    // 설정 보드 AP 에서 등록을 기다리는 최대(설정 보드 10분 창보다 길게)
#endif
#ifndef PROV_RESCUE_QUIET_MS
#define PROV_RESCUE_QUIET_MS  (10UL * 60UL * 1000UL)    // 값이 맞지 않는 설정 보드를 만난 뒤 다시 훑지 않는 시간
#endif

namespace comm {
namespace {

// ── 프레임 규격 (AgFrame.h / bridge.py 와 동일) ────────────────────
const uint8_t  MAGIC[4] = { 0xFF, 0xA3, 0x01, 0x01 };
const uint16_t AG_MAX_OPTIONS = 1023;
const uint16_t AG_MAX_JSON    = 1536;
const uint16_t TX_CAP = COMM_FRAME_BUF;
uint8_t txFrame[TX_CAP];

// ── 토픽 ──────────────────────────────────────────────────────────
const char TOPIC_ROOT[]  = "device/" DEVICE_NAME "/" DEVICE_SN;   // 클라이언트 ID 로도 씁니다
const char TOPIC_GROUP[] = "device/" DEVICE_NAME;

// ── 상태 ──────────────────────────────────────────────────────────
WiFiClientSecure secureClient;
PubSubClient     mqtt(secureClient);
Callbacks        cb = { nullptr, nullptr, nullptr, nullptr };

char     sessionId[33] = "";
uint32_t lastSeq = 0;
uint32_t published = 0;
uint32_t mqttAttempt = 0;
bool     netEnabled = false;

// ── 설정값(설정 보드에서 받음) ────────────────────────────────────
// Find = 저장된 설정값이 없어 설정 보드 AP 를 찾는 중, Run = 저장된 설정값으로 집 와이파이·브로커
enum class Mode : uint8_t { Off, Find, Run };
Mode mode = Mode::Off;
const char NVS_NS[] = "prov";
String cfgSsid, cfgPass, cfgUser, cfgBpw;   // 와이파이 이름·비밀번호·인스턴스 ID·브로커 비밀번호
char   apSsid[40] = "";                     // "<큐브>-AP"

uint32_t findNext = 0, findJoinAt = 0, fetchNext = 0;   // Find
bool     findJoining = false;
uint32_t wifiNext = 0, wifiJoinAt = 0;                   // Run: 저장된 와이파이 재시도
uint32_t wifiDelay = WIFI_RETRY_MIN_MS;
bool     wifiJoining = false;
bool     eraseRequested = false;                          // notify/erase
uint32_t eraseAt = 0;
// 저장된 와이파이에 못 붙는 동안 설정 보드 찾기(2026-11-30). Scanning = 주변 와이파이 훑는 중(기다리지 않음),
// Joining = 설정 보드 AP 에 붙는 중, OnAp = 붙어서 새 설정값을 기다리는 중(이동안 wifiConnected()·connected() 는 false)
enum class Rescue : uint8_t { None, Scanning, Joining, OnAp };
Rescue   rescue = Rescue::None;
uint8_t  wifiFails = 0;                                   // 저장된 와이파이 연속 실패
// 시각은 "마지막으로 한 때 + 지난 시간" 으로만 비교한다(millis 가 한 바퀴 돌아도 길어야 한 간격만 늦는다)
uint32_t rescueCheckAt = 0, rescueQuietAt = 0, rescueJoinAt = 0, rescueStartAt = 0, rescueFetchAt = 0;
bool     rescueQuiet = false, rescueFetchNow = false;

// ── 작은 도구 ─────────────────────────────────────────────────────
void write32(uint8_t* p, uint32_t n) {
  p[0] = n >> 24; p[1] = n >> 16; p[2] = n >> 8; p[3] = n;
}

uint32_t read32(const uint8_t* p) {
  return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

bool placeholder(const char* v) {
  return v == nullptr || v[0] == '\0' || strstr(v, "여기에") != nullptr || strstr(v, "YOUR_") != nullptr;
}

void makeSession() {
  snprintf(sessionId, sizeof(sessionId), "%08lx%08lx%08lx%08lx",
           (unsigned long)esp_random(), (unsigned long)esp_random(),
           (unsigned long)esp_random(), (unsigned long)esp_random());
}

// 프레임 옵션. 시각이 잡히면 last-modified 를 붙입니다(젯슨 프로젝트 펌웨어와 같은 모양).
void buildOptions(char* buf, size_t cap) {
  time_t now = time(nullptr);
  if (now > TIME_OK_EPOCH) {
    struct tm utc;
    gmtime_r(&now, &utc);
    char stamp[32];
    strftime(stamp, sizeof(stamp), "%Y-%m-%d %H:%M:%S", &utc);
    snprintf(buf, cap, "data-type=application/json\r\nlast-modified=%s", stamp);
  } else {
    snprintf(buf, cap, "data-type=application/json");
  }
}

// 프레임 머리(매직·옵션)를 쓰고 JSON 이 시작될 위치를 돌려줍니다. 0 = 실패.
uint16_t frameBegin(const char* options) {
  uint16_t opt = strlen(options);
  if (opt > AG_MAX_OPTIONS || (uint16_t)(12 + opt) >= TX_CAP) return 0;
  memcpy(txFrame, MAGIC, 4);
  write32(txFrame + 4, opt);
  memcpy(txFrame + 8, options, opt);
  return 12 + opt;
}

uint16_t frameEnd(uint16_t jsonStart, uint16_t jsonLen) {
  if (jsonLen == 0 || jsonLen > AG_MAX_JSON) return 0;
  write32(txFrame + jsonStart - 4, jsonLen);
  return jsonStart + jsonLen;
}

bool sendFrame(const char* suffix, uint16_t total) {
  if (total == 0 || !mqtt.connected()) return false;
  char topic[160];
  snprintf(topic, sizeof(topic), "%s%s", TOPIC_ROOT, suffix);
  bool ok = mqtt.publish(topic, txFrame, total, false);
  if (ok) published++;
  return ok;
}

// 받은 프레임을 풀어 JSON 본문 위치·길이를 돌려줍니다(AgFrame.h ag::decode 와 같은 검사).
bool decodeFrame(const uint8_t* payload, unsigned int size, const uint8_t** body, uint16_t* len) {
  if (size < 12 || memcmp(payload, MAGIC, 4) != 0) return false;
  uint32_t opt = read32(payload + 4);
  if (opt > AG_MAX_OPTIONS || 12UL + opt > size) return false;
  uint32_t dl = read32(payload + 8 + opt);
  if (dl > AG_MAX_JSON || 12UL + opt + dl != size) return false;
  const uint8_t* b = payload + 12 + opt;
  while (dl && b[dl - 1] == 0) dl--;   // Message::setValue 가 붙이는 꼬리 NUL
  *body = b;
  *len = (uint16_t)dl;
  return true;
}

// ── JSON 파서 (평문 1단계, strstr 기반) ───────────────────────────
const char* findValue(const char* json, uint16_t len, const char* key) {
  char needle[24];
  snprintf(needle, sizeof(needle), "\"%s\"", key);
  uint8_t nlen = strlen(needle);
  for (uint16_t i = 0; i + nlen < len; i++) {
    if (memcmp(json + i, needle, nlen) != 0) continue;
    uint16_t p = i + nlen;
    while (p < len && (json[p] == ' ' || json[p] == ':')) p++;
    return (p < len) ? (json + p) : nullptr;
  }
  return nullptr;
}

int parsePercent(const char* json, uint16_t len, const char* key) {
  const char* v = findValue(json, len, key);
  if (!v || *v < '0' || *v > '9') return -1;
  long n = strtol(v, nullptr, 10);
  return (n >= 0 && n <= 100) ? (int)n : -1;
}

bool parseBool(const char* json, uint16_t len, const char* key, bool* dst) {
  const char* v = findValue(json, len, key);
  if (!v) return false;
  if (strncmp(v, "true", 4) == 0)  { *dst = true;  return true; }
  if (strncmp(v, "false", 5) == 0) { *dst = false; return true; }
  return false;
}

// ── 제어 프레임 ───────────────────────────────────────────────────
void handleControl(const uint8_t* body, uint16_t len) {
  const char* json = (const char*)body;

  const char* sv = findValue(json, len, "session");
  const char* qv = findValue(json, len, "seq");
  if (!sv || !qv || *sv != '"') { publishAck(0, "invalid_fields"); return; }

  ControlCmd cmd;
  cmd.seq = strtoul(qv, nullptr, 10);
  int led1 = parsePercent(json, len, "led1");
  int led2 = parsePercent(json, len, "led2");
  int fan1 = parsePercent(json, len, "fan1");
  int fan2 = parsePercent(json, len, "fan2");
  bool pump = false;
  bool pumpOk = parseBool(json, len, "pump", &pump);
  if (cmd.seq == 0 || led1 < 0 || led2 < 0 || fan1 < 0 || fan2 < 0 || !pumpOk) {
    publishAck(cmd.seq, "invalid_fields");
    return;
  }
  if (strncmp(sv + 1, sessionId, 32) != 0) { publishAck(cmd.seq, "stale_session"); return; }
  if (cmd.seq <= lastSeq) { publishAck(cmd.seq, "duplicate_or_old_seq"); return; }
  lastSeq = cmd.seq;   // 거절되는 명령도 순번을 소비합니다(재전송 구분)

  cmd.led1 = (uint8_t)led1; cmd.led2 = (uint8_t)led2;
  cmd.fan1 = (uint8_t)fan1; cmd.fan2 = (uint8_t)fan2;
  cmd.pump = pump;

  Serial.printf("[RX] control seq=%lu fan1=%u fan2=%u led1=%u led2=%u pump=%s\n",
                (unsigned long)cmd.seq, cmd.fan1, cmd.fan2, cmd.led1, cmd.led2, pump ? "true" : "false");

  const char* result = cb.onControl ? cb.onControl(cmd) : "denied";
  publishAck(cmd.seq, result);
  Serial.printf("  [ACK] seq=%lu result=%s\n", (unsigned long)cmd.seq, result);
}

void onMqttMessage(char* topic, uint8_t* payload, unsigned int size) {
  if (strcmp(topic, TOPIC_GROUP) == 0) {
    if (cb.onRequestStatus) cb.onRequestStatus();
    return;
  }

  size_t rootLen = strlen(TOPIC_ROOT);
  if (strncmp(topic, TOPIC_ROOT, rootLen) != 0) return;
  const char* rest = topic + rootLen;   // "/notify/…"

  if (strcmp(rest, "/notify/public") == 0 || strcmp(rest, "/notify/request") == 0) {
    if (cb.onRequestTelemetry) cb.onRequestTelemetry();
    return;
  }

  // 대시보드 '연결 초기화'(서버가 평문 JSON {"cmd":"erase"} 발행). 본문은 보지 않는다.
  // 지우기·다시 시작은 tick() 에서 한다(콜백 안에서 끊지 않으려고).
  if (strcmp(rest, "/notify/erase") == 0) {
    if (!eraseRequested) {
      Serial.println("[PROV] 연결 초기화 명령 받음 → 설정값을 지우고 다시 시작합니다");
      eraseRequested = true;
      eraseAt = millis();
    }
    return;
  }

  const uint8_t* body = nullptr;
  uint16_t len = 0;

  if (strcmp(rest, "/notify/config") == 0) {
    if (!decodeFrame(payload, size, &body, &len)) {
      Serial.println("[RX] config — VALUE 프레임이 아닙니다(평문 JSON?). 무시");
      return;
    }
    if (cb.onConfig) cb.onConfig((const char*)body, len);
    return;
  }

  if (strcmp(rest, "/notify/control") == 0) {
    if (!decodeFrame(payload, size, &body, &len)) { publishAck(0, "invalid_frame"); return; }
    handleControl(body, len);
    return;
  }
}

void mqttConnectAttempt() {
  // 계정 = 설정 보드에서 받은 인스턴스 ID·브로커 비밀번호
  bool ok = mqtt.connect(TOPIC_ROOT, cfgUser.c_str(), cfgBpw.c_str());
  if (!ok) {
    Serial.printf("[MQTT] 접속 실패: state=%d (-2=서버/인증서, 4=계정 오류, 5=권한 없음)\n", mqtt.state());
    return;
  }
  makeSession();      // 접속마다 새 제어 세션. 순번은 0부터.
  lastSeq = 0;
  char filter[160];
  snprintf(filter, sizeof(filter), "%s/notify/#", TOPIC_ROOT);
  if (!(mqtt.subscribe(TOPIC_GROUP, 0) && mqtt.subscribe(filter, 0))) {
    Serial.println("[MQTT] 구독 실패 — 연결을 끊고 다시 시도합니다");
    mqtt.disconnect();
    return;
  }
  Serial.printf("[MQTT] 연결됨. 구독 완료:\n       %s\n       %s\n       session=%s\n",
                TOPIC_GROUP, filter, sessionId);
  if (cb.onRequestStatus) cb.onRequestStatus();
  if (cb.onRequestTelemetry) cb.onRequestTelemetry();
}

// ── 설정값: 저장·읽기·지우기 (NVS 이름공간 "prov") ─────────────────
void clearSettings() {
  Preferences p;
  if (p.begin(NVS_NS, false)) {
    p.clear();
    p.end();
  }
  cfgSsid = cfgPass = cfgUser = cfgBpw = "";
}

// 설정값과 함께 시리얼(sn)을 저장하고, 읽을 때 secrets.h 의 DEVICE_SN 과 다르면(펌웨어를 다른 시리얼로
// 다시 올림) 버린다. 시리얼 기록이 없는 값(1.8.0·0.7.1-captime-prov 가 저장)도 버린다(2026-11-18 사용자 결정).
bool loadSettings() {
  Preferences p;
  if (!p.begin(NVS_NS, true)) return false;   // 처음에는 이름공간이 없다(= 설정값 없음)
  cfgSsid = p.getString("ssid", "");
  cfgPass = p.getString("pass", "");
  cfgUser = p.getString("iid", "");
  cfgBpw  = p.getString("bpw", "");
  String savedSn = p.getString("sn", "");
  p.end();
  bool complete = cfgSsid.length() && cfgUser.length() && cfgBpw.length();
  if (complete && savedSn != DEVICE_SN) {
    Serial.printf("[PROV] 저장된 설정값의 시리얼(%s)이 이 펌웨어(%s)와 다릅니다 — 버리고 설정 보드를 찾습니다\n",
                  savedSn.length() ? savedSn.c_str() : "기록 없음", DEVICE_SN);
    clearSettings();
    return false;
  }
  return complete;
}

bool saveSettings(const String& ssid, const String& pass, const String& iid, const String& bpw) {
  Preferences p;
  if (!p.begin(NVS_NS, false)) return false;
  bool ok = p.putString("ssid", ssid) == ssid.length() && p.putString("pass", pass) == pass.length() &&
            p.putString("iid", iid) == iid.length() && p.putString("bpw", bpw) == bpw.length() &&
            p.putString("sn", DEVICE_SN) == strlen(DEVICE_SN);
  p.end();
  return ok && loadSettings();
}

// 설정 보드 /settings 응답에서 문자열 값 하나. 설정 보드는 " · \ · 제어문자(\u00XX)만 이스케이프하지만
// 다른 이스케이프도 받아 둔다. 없거나 문자열이 아니면 false.
bool jsonStr(const String& body, const char* key, String* out) {
  String needle = String("\"") + key + "\"";
  int p = body.indexOf(needle);
  if (p < 0) return false;
  p += needle.length();
  while (p < (int)body.length() && (body[p] == ' ' || body[p] == ':')) p++;
  if (p >= (int)body.length() || body[p] != '"') return false;
  p++;
  String v;
  while (p < (int)body.length()) {
    char c = body[p++];
    if (c == '"') { *out = v; return true; }
    if (c != '\\') { v += c; continue; }
    if (p >= (int)body.length()) return false;
    char e = body[p++];
    switch (e) {
      case 'n': v += '\n'; break;
      case 't': v += '\t'; break;
      case 'r': v += '\r'; break;
      case 'b': v += '\b'; break;
      case 'f': v += '\f'; break;
      case 'u': {
        if (p + 4 > (int)body.length()) return false;
        uint32_t cp = strtoul(body.substring(p, p + 4).c_str(), nullptr, 16);
        p += 4;
        if (cp < 0x80) { v += (char)cp; }
        else if (cp < 0x800) { v += (char)(0xC0 | (cp >> 6)); v += (char)(0x80 | (cp & 0x3F)); }
        else { v += (char)(0xE0 | (cp >> 12)); v += (char)(0x80 | ((cp >> 6) & 0x3F)); v += (char)(0x80 | (cp & 0x3F)); }
        break;
      }
      default: v += e; break;   // \" \\ \/
    }
  }
  return false;
}

// ── 설정 보드에서 받기 ─────────────────────────────────────────────
// 반환: 200 = 받아서 저장함, 409 = 설정 보드가 아직 등록 전, 403 = 이 큐브 장치가 아님, 음수 = 접속·형식 오류
// sameOnly(2026-11-30, 저장된 와이파이에 못 붙어 찾은 경우): 인스턴스 ID·브로커 비밀번호가 지금 저장된 값과 같을 때만
// 받는다(바뀌는 것은 와이파이 이름·비밀번호뿐). 다르면 저장하지 않고 412 — 비밀번호 없는 AP 를 흉내 낸 가짜를 막는다.
int fetchSettings(bool sameOnly = false) {
  WiFiClient client;
  HTTPClient http;
  String url = String("http://") + WiFi.gatewayIP().toString() + "/settings?sn=" DEVICE_SN;
  if (!http.begin(client, url)) return -1;
  http.setTimeout(PROV_HTTP_TIMEOUT_MS);
  int code = http.GET();
  String body = (code == 200) ? http.getString() : String();
  http.end();
  if (code != 200) return code;
  String ssid, pass, iid, bpw;
  if (!jsonStr(body, "wifi_ssid", &ssid) || !jsonStr(body, "wifi_pass", &pass) ||
      !jsonStr(body, "instance_id", &iid) || !jsonStr(body, "broker_password", &bpw) ||
      !ssid.length() || !iid.length() || !bpw.length()) {
    Serial.println("[PROV] 설정 보드 응답 형식이 아닙니다");
    return -2;
  }
  if (sameOnly && (iid != cfgUser || bpw != cfgBpw)) return 412;
  if (!saveSettings(ssid, pass, iid, bpw)) {
    Serial.println("[PROV] 설정값 저장 실패(NVS)");
    return -3;
  }
  return 200;
}

// 저장된 설정값으로 집 와이파이·브로커 접속을 시작한다(부팅 때, 또는 설정 보드에서 받은 직후)
void startRun() {
  mode = Mode::Run;
  findJoining = false;
  if (rescue == Rescue::Scanning) WiFi.scanDelete();
  rescue = Rescue::None;
  wifiFails = 0;
  rescueCheckAt = millis();
  rescueQuiet = false;
  WiFi.disconnect(false);
  wifiDelay = WIFI_RETRY_MIN_MS;
  wifiNext = millis();
  wifiJoining = false;
  mqttAttempt = millis() - NETWORK_RETRY_MS;
  Serial.printf("[NET] 설정값으로 접속: Wi-Fi %s → %s:%d (TLS) | 계정 %s | 클라이언트 %s\n",
                cfgSsid.c_str(), MQTT_HOST, MQTT_PORT, cfgUser.c_str(), TOPIC_ROOT);
}

void startFind() {
  mode = Mode::Find;
  findJoining = false;
  findNext = millis();
  fetchNext = millis();
  Serial.printf("[PROV] 저장된 설정값 없음 → 설정 보드 와이파이 \"%s\" 를 %lu초마다 찾습니다\n",
                apSsid, (unsigned long)(PROV_FIND_MS / 1000));
}

// 설정 보드 AP 찾기 → 붙으면 /settings 받기. 다른 이름의 와이파이에는 붙지 않는다.
void findTick() {
  uint32_t now = millis();
  if (WiFi.status() == WL_CONNECTED) {
    findJoining = false;
    if ((int32_t)(now - fetchNext) < 0) return;
    fetchNext = now + PROV_FIND_MS;
    int code = fetchSettings();
    if (code == 200) {
      Serial.printf("[PROV] 설정 보드 %s 에서 설정값을 받아 저장했습니다\n", apSsid);
      startRun();
    } else if (code == 409) {
      Serial.println("[PROV] 설정 보드가 아직 등록 전 — 휴대폰으로 와이파이·등록 코드를 넣으면 받아 갑니다");
    } else if (code == 403) {
      Serial.printf("[PROV] 설정 보드가 거절(이 큐브의 장치가 아님) — secrets.h DEVICE_SN \"%s\" 확인\n", DEVICE_SN);
    } else {
      Serial.printf("[PROV] 설정값 받기 실패(%d) — %lu초 뒤 다시\n", code, (unsigned long)(PROV_FIND_MS / 1000));
    }
    return;
  }
  if (findJoining) {
    if ((uint32_t)(now - findJoinAt) < PROV_JOIN_TIMEOUT_MS) return;
    findJoining = false;
    WiFi.disconnect(false);
    Serial.printf("[PROV] 설정 보드 와이파이 \"%s\" 에 붙지 못함 — %lu초 뒤 다시\n",
                  apSsid, (unsigned long)(PROV_FIND_MS / 1000));
  }
  if ((int32_t)(now - findNext) < 0) return;
  findNext = now + PROV_FIND_MS;
  WiFi.begin(apSsid);   // 비밀번호 없는 AP
  findJoinAt = now;
  findJoining = true;
  fetchNext = now;      // 붙으면 바로 받는다
}

// ── 저장된 와이파이에 못 붙는 동안 설정 보드 찾기 (2026-11-30) ─────────
// 설정 보드는 설정값이 없을 때(처음, 또는 지우기·플러그 버튼 5번 뒤)만 AP 를 연다. 그래서 공유기가 잠깐 꺼진 때는
// 찾아도 없고, 공유기를 바꿔 설정 보드를 다시 등록할 때만 찾아진다.
void rescueEnd(const char* why, uint32_t quietMs) {
  uint32_t now = millis();
  Serial.printf("[PROV] 설정 보드 \"%s\" 에서 받기 그만둠(%s) — 저장된 와이파이 %s 로 다시\n", apSsid, why, cfgSsid.c_str());
  rescue = Rescue::None;
  WiFi.disconnect(false);
  wifiNext = now;                                        // 저장된 와이파이를 바로 다시
  rescueCheckAt = now;
  if (quietMs) { rescueQuiet = true; rescueQuietAt = now; }
}

void rescueScanCheck() {
  int16_t n = WiFi.scanComplete();
  if (n == WIFI_SCAN_RUNNING) return;
  bool found = false;
  for (int16_t i = 0; i < n; i++) {
    if (WiFi.SSID(i) == apSsid) { found = true; break; }
  }
  WiFi.scanDelete();
  rescue = Rescue::None;
  if (!found) return;
  Serial.printf("[PROV] 저장된 와이파이 %s 에 못 붙는 동안 설정 보드 \"%s\" 가 보임 — 새 와이파이 값을 받아 봅니다\n",
                cfgSsid.c_str(), apSsid);
  WiFi.disconnect(false);
  WiFi.begin(apSsid);                                    // 비밀번호 없는 AP
  rescue = Rescue::Joining;
  rescueJoinAt = rescueStartAt = millis();
}

void rescueTick() {
  uint32_t now = millis();
  if (rescue == Rescue::Joining) {
    if (WiFi.status() == WL_CONNECTED) {
      rescue = Rescue::OnAp;
      rescueFetchNow = true;                             // 붙으면 바로 받는다
      return;
    }
    if ((uint32_t)(now - rescueJoinAt) >= PROV_JOIN_TIMEOUT_MS) rescueEnd("AP 에 붙지 못함", 0);
    return;
  }
  if (WiFi.status() != WL_CONNECTED) { rescueEnd("AP 가 끊김", 0); return; }
  if ((uint32_t)(now - rescueStartAt) >= PROV_RESCUE_MAX_MS) { rescueEnd("등록을 기다리다 시간 초과", 0); return; }
  if (!rescueFetchNow && (uint32_t)(now - rescueFetchAt) < PROV_FIND_MS) return;
  rescueFetchNow = false;
  rescueFetchAt = now;
  int code = fetchSettings(true);
  if (code == 200) {
    Serial.printf("[PROV] 설정 보드 %s 에서 새 와이파이(%s)를 받았습니다 — 그 와이파이로 붙습니다\n", apSsid, cfgSsid.c_str());
    startRun();
  } else if (code == 409) {
    Serial.println("[PROV] 설정 보드가 아직 등록 전 — 휴대폰으로 새 와이파이를 넣으면 받아 갑니다");
  } else if (code == 412) {
    rescueEnd("인스턴스·브로커 비밀번호가 저장된 값과 달라 받지 않음", PROV_RESCUE_QUIET_MS);
  } else if (code == 403) {
    rescueEnd("이 큐브의 장치가 아니라고 거절", PROV_RESCUE_QUIET_MS);
  } else {
    Serial.printf("[PROV] 설정값 받기 실패(%d) — %lu초 뒤 다시\n", code, (unsigned long)(PROV_FIND_MS / 1000));
  }
}

// 저장된 와이파이 유지. 못 붙으면 설정값은 그대로 두고 5초부터 2배씩 최대 10분 간격으로 다시(사용자 결정).
// 한 번이라도 못 붙으면 그 사이사이 PROV_RESCUE_CHECK_MS 마다 같은 큐브 설정 보드 AP 를 훑는다(2026-11-30).
// 반환 = 집 와이파이에 붙어 있는지.
bool runWifiTick() {
  uint32_t now = millis();
  if (rescue == Rescue::Joining || rescue == Rescue::OnAp) { rescueTick(); return false; }
  if (WiFi.status() == WL_CONNECTED) {
    if (wifiJoining) Serial.printf("[NET] Wi-Fi %s 연결됨 (%s)\n", cfgSsid.c_str(), WiFi.localIP().toString().c_str());
    wifiJoining = false;
    wifiDelay = WIFI_RETRY_MIN_MS;
    wifiFails = 0;
    wifiNext = now;   // 2026-11-30: 오래 붙어 있다 끊겨도(millis 24.8일 넘음) 다시 붙기가 미뤄지지 않게 늘 새로
    if (rescue == Rescue::Scanning) { WiFi.scanDelete(); rescue = Rescue::None; }
    return true;
  }
  if (mqtt.connected()) mqtt.disconnect();
  if (rescue == Rescue::Scanning) { rescueScanCheck(); return false; }
  if (wifiJoining) {
    if ((uint32_t)(now - wifiJoinAt) < WIFI_JOIN_TIMEOUT_MS) return false;
    wifiJoining = false;
    WiFi.disconnect(false);
    wifiNext = now + wifiDelay;
    if (wifiFails < 255) wifiFails++;
    Serial.printf("[NET] Wi-Fi %s 접속 실패 — %lu초 뒤 다시 (설정값은 그대로)\n",
                  cfgSsid.c_str(), (unsigned long)(wifiDelay / 1000));
    wifiDelay = (wifiDelay >= WIFI_RETRY_MAX_MS / 2) ? WIFI_RETRY_MAX_MS : wifiDelay * 2;
    return false;
  }
  if (rescueQuiet && (uint32_t)(now - rescueQuietAt) >= PROV_RESCUE_QUIET_MS) rescueQuiet = false;
  if (wifiFails > 0 && !rescueQuiet && (uint32_t)(now - rescueCheckAt) >= PROV_RESCUE_CHECK_MS) {
    rescueCheckAt = now;
    if (WiFi.scanNetworks(true, false) == WIFI_SCAN_RUNNING) rescue = Rescue::Scanning;   // 기다리지 않는 훑기
    return false;
  }
  if ((int32_t)(now - wifiNext) < 0) return false;
  WiFi.begin(cfgSsid.c_str(), cfgPass.length() ? cfgPass.c_str() : nullptr);
  wifiJoinAt = now;
  wifiJoining = true;
  return false;
}

// notify/erase 뒤: 설정값을 지우고 다시 시작한다(다시 켜지면 설정 보드를 찾는다).
void eraseTick() {
  if (!eraseRequested || (uint32_t)(millis() - eraseAt) < ERASE_RESTART_DELAY_MS) return;
  clearSettings();
  Serial.println("[PROV] 설정값을 지웠습니다 — 다시 시작");
  if (mqtt.connected()) mqtt.disconnect();
  WiFi.disconnect(false);
  delay(200);
  ESP.restart();
}

}  // namespace

// ──────────────────────────────────────────────────── 공개 API

bool begin(const Callbacks& callbacks) {
  cb = callbacks;
  makeSession();

  if (placeholder(MQTT_HOST)) {
    Serial.println("★ secrets.h 의 MQTT_HOST(서버 주소)를 먼저 채우세요. 네트워크를 시작하지 않습니다. ★");
    Serial.println("  센서·팬·모터·LED 는 시리얼로 계속 다룰 수 있습니다.");
    netEnabled = false;
    return false;
  }

  // 설정 보드 AP 이름 = 큐브 시리얼 + "-AP". 큐브 시리얼 = DEVICE_SN 의 '-' 앞(CUBE001-C1 → CUBE001)
  const char* dash = strchr(DEVICE_SN, '-');
  size_t cubeLen = dash ? (size_t)(dash - DEVICE_SN) : strlen(DEVICE_SN);
  snprintf(apSsid, sizeof(apSsid), "%.*s-AP", (int)cubeLen, DEVICE_SN);

  WiFi.persistent(false);       // 접속 시도마다 와이파이 정보를 플래시에 쓰지 않는다(10초마다 찾으므로)
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false); // 재시도 간격은 이 모듈이 정한다
  configTime(0, 0, "pool.ntp.org", "time.google.com");

  secureClient.setCACert(MQTT_CA_PEM);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMqttMessage);
  mqtt.setKeepAlive(MQTT_KEEPALIVE_S);
  mqtt.setSocketTimeout(MQTT_SOCKET_S);
  if (!mqtt.setBufferSize(COMM_FRAME_BUF)) Serial.println("[MQTT][경고] 버퍼 할당 실패");

  netEnabled = true;
  if (loadSettings()) startRun();
  else startFind();
  return true;
}

void tick() {
  if (!netEnabled) return;
  eraseTick();
  if (mode == Mode::Find) { findTick(); return; }
  if (!runWifiTick()) return;
  uint32_t now = millis();

  if (!mqtt.connected()) {
    // 시계가 잡히기 전에는 붙지 않습니다. 인증서 유효기간 검사가 실패합니다.
    if ((uint32_t)(now - mqttAttempt) < NETWORK_RETRY_MS || !timeReady()) return;
    mqttAttempt = now;
    mqttConnectAttempt();
    return;
  }

  mqtt.loop();
}

void tickWifi() {
  if (!netEnabled) return;
  eraseTick();
  if (mode == Mode::Find) { findTick(); return; }
  runWifiTick();
}

// 설정 보드 AP 에 붙어 새 값을 기다리는 동안(rescue)은 집 와이파이가 아니므로 false(원격 업로드·hello 가 켜지지 않게)
bool wifiConnected()       { return netEnabled && mode == Mode::Run && rescue == Rescue::None && WiFi.status() == WL_CONNECTED; }
bool connected()           { return netEnabled && mode == Mode::Run && rescue == Rescue::None && mqtt.connected(); }
bool provisioned()         { return mode == Mode::Run; }
const char* brokerUser()   { return cfgUser.c_str(); }
const char* brokerPass()   { return cfgBpw.c_str(); }
bool timeReady()           { return time(nullptr) > TIME_OK_EPOCH; }
bool networkEnabled()      { return netEnabled; }
const char* session()      { return sessionId; }
uint32_t lastReceivedSeq() { return lastSeq; }
uint32_t publishedCount()  { return published; }

void reconnect() {
  if (!netEnabled) { Serial.println("[NET] secrets.h 의 서버 주소가 비어 있어 네트워크가 꺼져 있습니다"); return; }
  if (mode == Mode::Find) {
    Serial.printf("[PROV] 설정 보드 \"%s\" 를 지금 다시 찾습니다\n", apSsid);
    findJoining = false;
    WiFi.disconnect(false);
    findNext = fetchNext = millis();
    return;
  }
  Serial.println("[NET] 다시 접속합니다");
  mqtt.disconnect();
  if (rescue == Rescue::Scanning) WiFi.scanDelete();
  rescue = Rescue::None;
  rescueCheckAt = millis();
  WiFi.disconnect(false);
  wifiJoining = false;
  wifiDelay = WIFI_RETRY_MIN_MS;
  wifiNext = millis();
  mqttAttempt = millis() - NETWORK_RETRY_MS;
}

bool publishf(const char* suffix, const char* fmt, ...) {
  if (!mqtt.connected()) return false;
  char opt[80];
  buildOptions(opt, sizeof(opt));
  uint16_t start = frameBegin(opt);
  if (!start) return false;

  char* j = (char*)(txFrame + start);
  uint16_t cap = TX_CAP - start;
  va_list ap;
  va_start(ap, fmt);
  int n = vsnprintf(j, cap, fmt, ap);
  va_end(ap);
  if (n <= 0 || (uint16_t)n >= cap) {
    Serial.printf("[MQTT][경고] %s 프레임이 버퍼(%u)를 넘어 버립니다\n", suffix, (unsigned)cap);
    return false;
  }
  return sendFrame(suffix, frameEnd(start, (uint16_t)n));
}

bool publishAck(uint32_t seq, const char* result) {
  return publishf("/ack", "{\"session\":\"%s\",\"seq\":%lu,\"result\":\"%s\"}",
                  sessionId, (unsigned long)seq, result);
}

bool jsonInt(const char* json, uint16_t len, const char* key, int* out) {
  const char* v = findValue(json, len, key);
  if (!v) return false;
  if (*v != '-' && (*v < '0' || *v > '9')) return false;
  *out = (int)strtol(v, nullptr, 10);
  return true;
}

void printNetInfo() {
  Serial.println("── 네트워크 ───────────────────────────────────");
  if (!netEnabled) {
    Serial.println("  secrets.h 의 서버 주소가 비어 있어 네트워크를 켜지 않았습니다");
  } else if (mode == Mode::Find) {
    Serial.printf("  설정값    : 없음 — 설정 보드 \"%s\" 찾는 중 (%s)\n", apSsid,
                  WiFi.status() == WL_CONNECTED ? "AP 에 붙음, 받기 대기" : "AP 못 찾음");
  } else {
    Serial.printf("  설정값    : 저장됨 (계정 %s, 설정 보드 %s 에서 받음)\n", cfgUser.c_str(), apSsid);
    Serial.printf("  Wi-Fi     : %s (SSID %s)%s\n",
                  wifiConnected() ? "연결됨" : "끊김", cfgSsid.c_str(),
                  (!wifiConnected() && wifiDelay > WIFI_RETRY_MIN_MS) ? " — 재시도 간격 늘리는 중" : "");
    if (rescue != Rescue::None || wifiFails > 0)
      Serial.printf("  설정 보드 : %s (연속 실패 %u번%s)\n",
                    rescue == Rescue::Scanning ? "훑는 중" : rescue == Rescue::Joining ? "AP 에 붙는 중" :
                    rescue == Rescue::OnAp ? "AP 에서 새 값 기다리는 중" : "못 붙는 동안 15초마다 찾음",
                    (unsigned)wifiFails, rescueQuiet ? ", 값이 달라 잠시 쉼" : "");
    if (wifiConnected()) {
      Serial.printf("  주소      : %s / 게이트웨이 %s\n",
                    WiFi.localIP().toString().c_str(), WiFi.gatewayIP().toString().c_str());
      Serial.printf("  신호      : %d dBm\n", (int)WiFi.RSSI());
    }
    time_t now = time(nullptr);
    if (now > TIME_OK_EPOCH) {
      struct tm utc; gmtime_r(&now, &utc);
      char stamp[32]; strftime(stamp, sizeof(stamp), "%Y-%m-%d %H:%M:%S", &utc);
      Serial.printf("  시계      : %s UTC (동기화됨)\n", stamp);
    } else {
      Serial.println("  시계      : 아직 동기화 안 됨 — 그때까지 MQTT 접속을 미룹니다");
    }
    Serial.printf("  브로커    : %s:%d (%s)\n", MQTT_HOST, MQTT_PORT, mqtt.connected() ? "연결됨" : "끊김");
  }
  Serial.printf("  클라이언트: %s\n", TOPIC_ROOT);
  Serial.printf("  세션      : %s | 마지막 순번 %lu\n", sessionId, (unsigned long)lastSeq);
  Serial.printf("  발행 누적 : %lu\n", (unsigned long)published);
  Serial.printf("  힙 여유   : %u B\n", (unsigned)ESP.getFreeHeap());
  Serial.println("───────────────────────────────────────────────");
}

}  // namespace comm
