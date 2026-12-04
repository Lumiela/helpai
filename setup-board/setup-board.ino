/*
 * setup-board.ino — 설정 보드(ESP32-CAM, 시리얼 <큐브>-AP) 펌웨어 시험판 setup-board-0.1.2
 *   0.1.1 (2026-11-16): 캡티브 창을 띄우지 않고 대시보드 QR 을 입구로(인터넷 확인 요청에 "있음" 응답) — 사용자 결정
 *   0.1.2 (2026-11-18): 설정값과 함께 시리얼을 저장, 부팅 때 시리얼이 다르면 저장된 값을 버림 — 사용자 결정
 *   0.1.3 (2026-11-19): LAN 원격 업로드(ArduinoOTA) — 사용자 지시. 동작 모드에서만 켜짐, 분할 = Minimal SPIFFS
 *   0.1.4 (2026-11-19): AP 를 연 설정 모드에서도 원격 업로드 — 사용자 결정 "AP에서도 되게"(설정 보드만)
 *   0.1.5 (2026-11-30): 짧은 부팅 4번이면 설정값 지우기(플러그 버튼 5번 = 전원 신호) — 사용자 지시
 *   0.1.6 (2026-11-30): 플러그 첫 설정 — 사용자 결정 "설정 보드로", "하나만 보이면 자동", "전원이 켜지면 바로"
 *   계획서: edgeserver-JS/2026-11-16_설정보드장치등록_계획서_랩탑ClaudeCode.md (§2·§6·§7)
 *   작업일지: esp32/setup-board/2026-11-16_설정보드_작업일지_랩탑ClaudeCode.md
 *
 * 하는 일 (크기 시험판에 최종 기능을 모두 넣음, §7 5-1)
 *  1) 전원이 켜졌을 때 저장된 설정값이 없으면 AP(이름 = DEVICE_SN, 비밀번호 없음)를 열고
 *     설정 페이지(192.168.4.1)를 준비한다. 0.1.1 부터 휴대폰 캡티브 창은 띄우지 않고,
 *     사용자는 AP 에 연결한 뒤 대시보드 QR 을 휴대폰 카메라로 스캔해 들어온다.
 *  2) 휴대폰에서 집 와이파이 이름·비밀번호와 등록 코드(직접 입력, 또는 대시보드 QR 의
 *     /register?code=… 링크)를 받으면 AP 를 연 채로 집 와이파이에 붙고,
 *     서버 API_BASE/dev/provision/register 에 코드로 등록해 인스턴스 ID·브로커 비밀번호를 받는다.
 *  3) 같은 큐브의 보드(<큐브>, <큐브>-C<번호>)는 이 AP 에 붙어 /settings?sn=… 로 설정값을 받아 간다.
 *  4) 브로커(MQTT)에 붙어 기다리다 서버가 device/<앱>/<SN>/notify/ap_stop 을 보내면
 *     그때 설정값을 저장하고(등록이 끝난 뒤에만 저장, §7-2) 잠시 뒤 AP 를 끈다.
 *  5) 입력 뒤 10분 안에 끝나지 않으면 입력값을 버리고 AP 를 끈다. 전원을 다시 넣으면
 *     설정값이 없으므로 AP 가 다시 켜진다(§7 5-6).
 *  6) 설정값이 저장된 뒤에는 브로커에 붙어 notify/erase(대시보드 지우기 명령)를 기다린다.
 *     받으면 설정값을 지우고 다시 시작해 AP 를 연다. 접속에 실패하면 설정은 그대로 두고
 *     재시도 간격을 2배씩 늘린다(§7 5-7).
 *  7) (0.1.6) 저장된 설정값으로 동작하는 동안 전원이 켜진 뒤·첫 등록 직후·서버 명령(notify/plug_setup) 때
 *     주변의 열린 플러그 와이파이(ShellyPlugMG3-…)를 훑어, 딱 하나이고 공장 상태면 집 와이파이·브로커를 넣고
 *     재부팅시킨다. 나머지 설정은 네이버 plug-agent 가 MQTT 로. 결과는 device/<앱>/<SN>/plug_setup.
 * 카메라는 쓰지 않는다(일단 설정 전용, §2-5). 시리얼 's' = 상태 출력, 'p' = 플러그 훑기(0.1.6).
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <WebServer.h>
#include <DNSServer.h>
#include <HTTPClient.h>
#include <PubSubClient.h>
#include <Preferences.h>
#include <time.h>
#include <esp_system.h>   // 0.1.5: esp_reset_reason()

#include "config.h"
#include "secrets.h"
#include "certs.h"
#include "page.h"

#if ENABLE_LAN_OTA
#include <ArduinoOTA.h>   // 0.1.3: LAN 원격 업로드 (코어 내장)
#endif
#ifndef OTA_PASSWORD
#define OTA_PASSWORD ""   // secrets.h 에 없으면 원격 업로드를 켜지 않는다
#endif

// 함수는 모두 쓰기 전에 정의해 둔다(아두이노 빌드가 만드는 자동 선언에 기대지 않는다).
// .ino 라서 이름 없는 namespace 는 쓰지 않는다 — 자동 선언과 겹치면 호출이 모호해진다.

const char TOPIC_ROOT[] = "device/" DEVICE_NAME "/" DEVICE_SN;   // MQTT 클라이언트 ID 로도 쓴다

enum class Mode { Setup, Run, Off };   // Setup = AP 열림, Run = 저장된 설정으로 접속, Off = 10분 초과 뒤 대기
enum class Step { Idle, Joining, JoinFailed, Registering, RegFailed, Waiting, Done, Failed };

WebServer web(80);
DNSServer dns;
Preferences prefs;
WiFiClient plainMqtt;
WiFiClientSecure secureMqtt;
PubSubClient mqtt;

Mode mode = Mode::Setup;
Step step = Step::Idle;
String cubeSn;                        // DEVICE_SN 에서 -AP 를 뗀 값
String inSsid, inPass, inCode;        // 휴대폰에서 받은 값 — 등록이 끝나기 전에는 RAM 에만
String instanceId, brokerPw;          // 서버가 돌려준 값
String regMessage;                    // 등록 실패 사유(서버 detail)
bool netOk = true;                    // secrets.h 가 채워졌는지
bool timerOn = false;                 // 10분 창
uint32_t inputAt = 0, joinAt = 0, regWaitAt = 0, doneAt = 0, lastMqttTry = 0;
uint32_t fetched = 0;                 // /settings 응답 수

// Run 모드: 접속 실패 때 2배씩 늘리는 재시도
uint32_t retryDelay = RETRY_MIN_MS;
uint32_t nextTry = 0;
bool joining = false;

// 0.1.6 플러그 첫 설정 (config.h PLUG_*)
bool plugWanted = false;          // 다음 차례에 주변 플러그를 훑는다(동작 모드에서만)
const char* plugReason = "";      // boot | registered | server | serial
String plugResult;                // 마지막 결과 JSON(비밀값 없음) — 브로커에 다시 붙으면 한 번 발행
bool plugResultPending = false;

// ── 작은 도구 ────────────────────────────────────────────────────
bool placeholder(const char* v) {
  return v == nullptr || v[0] == '\0' || strstr(v, "여기에") != nullptr;
}

bool timeReady() { return time(nullptr) > (time_t)TIME_OK_EPOCH; }
bool apiTls() { return strncmp(API_BASE, "https://", 8) == 0; }
bool canStart() { return step == Step::Idle || step == Step::JoinFailed || step == Step::RegFailed; }

String jsonEscape(const String& s) {
  String o;
  o.reserve(s.length() + 8);
  for (size_t i = 0; i < s.length(); i++) {
    char c = s[i];
    if (c == '"' || c == '\\') { o += '\\'; o += c; }
    else if ((uint8_t)c < 0x20) { char b[8]; snprintf(b, sizeof(b), "\\u%04x", (unsigned)(uint8_t)c); o += b; }
    else o += c;
  }
  return o;
}

// 평문 JSON 에서 문자열 값 하나를 꺼낸다(없거나 문자열이 아니면 빈 값).
String jsonGet(const String& body, const char* key) {
  String needle = String("\"") + key + "\"";
  int i = body.indexOf(needle);
  if (i < 0) return String();
  int n = (int)body.length();
  i += needle.length();
  while (i < n && (body[i] == ' ' || body[i] == ':')) i++;
  if (i >= n || body[i] != '"') return String();
  String out;
  for (i++; i < n; i++) {
    char ch = body[i];
    if (ch == '"') return out;
    if (ch == '\\' && i + 1 < n) {
      char e = body[++i];
      if (e == 'n') out += '\n';
      else if (e == 't') out += '\t';
      else if (e == 'u') out += "\\u";   // \uXXXX 는 그대로 둔다(서버는 UTF-8 로 보낸다)
      else out += e;
      continue;
    }
    out += ch;
  }
  return String();
}

// 등록 코드: 대문자·숫자·하이픈만 남긴다(대시보드 코드 = XXXX-XXXX, 하이픈 없이 넣어도 서버가 같은 코드로 본다)
String cleanCode(String raw) {
  raw.trim();
  raw.toUpperCase();
  String o;
  for (size_t i = 0; i < raw.length() && o.length() < 16; i++) {
    char c = raw[i];
    if ((c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '-') o += c;
  }
  return o;
}

// 이 큐브의 보드인지: <큐브> 또는 <큐브>-C<번호 1~2자리>
bool belongsToCube(const String& sn) {
  if (sn == cubeSn) return true;
  String pre = cubeSn + "-C";
  if (!sn.startsWith(pre)) return false;
  String n = sn.substring(pre.length());
  if (n.length() < 1 || n.length() > 2) return false;
  for (size_t i = 0; i < n.length(); i++) if (!isDigit(n[i])) return false;
  return true;
}

const char* stepName(Step s) {
  switch (s) {
    case Step::Idle: return "idle";
    case Step::Joining: return "joining";
    case Step::JoinFailed: return "join_failed";
    case Step::Registering: return "registering";
    case Step::RegFailed: return "register_failed";
    case Step::Waiting: return "waiting";
    case Step::Done: return "done";
    case Step::Failed: return "failed";
  }
  return "?";
}

// ── 저장된 설정값(NVS, 이름공간 prov) ─────────────────────────────
void eraseSettings() {
  prefs.begin("prov", false);
  prefs.clear();
  prefs.end();
}

// 0.1.2 (2026-11-18 사용자 결정): 설정값과 함께 시리얼(sn)을 저장하고, 부팅 때 secrets.h 의 DEVICE_SN 과
// 다르면(펌웨어를 다른 시리얼로 다시 올림) 저장된 값을 버린다. 시리얼 기록이 없는 값(0.1.1 이 저장)도 버린다.
bool loadSaved() {
  prefs.begin("prov", false);
  inSsid = prefs.getString("ssid", "");
  inPass = prefs.getString("pass", "");
  instanceId = prefs.getString("iid", "");
  brokerPw = prefs.getString("bpw", "");
  String savedSn = prefs.getString("sn", "");
  prefs.end();
  bool complete = inSsid.length() > 0 && instanceId.length() > 0 && brokerPw.length() > 0;
  if (complete && savedSn != DEVICE_SN) {
    Serial.printf("[BOOT] 저장된 설정값의 시리얼(%s)이 이 펌웨어(%s)와 다르다 — 버리고 AP 를 연다\n",
                  savedSn.length() ? savedSn.c_str() : "기록 없음", DEVICE_SN);
    eraseSettings();
    inSsid = inPass = instanceId = brokerPw = "";
    return false;
  }
  return complete;
}

// ── 짧은 부팅 세기 (0.1.5, config.h QUICK_BOOT_*) ───────────────────
// 켜질 때마다 1 을 더하고, QUICK_BOOT_SHORT_MS 동안 켜져 있으면 0 으로. QUICK_BOOT_RESET 번이 되면 설정값을 지운다.
// 이름공간 qboot 는 prov 와 따로라 eraseSettings() 가 지우지 않는다. 쓰기는 부팅마다 한두 번뿐이다.
bool quickBootCleared = false;

void quickBootCheck() {
#if QUICK_BOOT_RESET > 0
  // 전원이 끊겼다 들어온 부팅만 센다. 소프트웨어 재시작·오류 재시작이 되풀이될 때 설정값이 지워지지 않게
  esp_reset_reason_t why = esp_reset_reason();
  bool power = (why == ESP_RST_POWERON || why == ESP_RST_BROWNOUT);
  prefs.begin("qboot", false);
  uint8_t n = prefs.getUChar("n", 0);
  if (!power) {
    if (n != 0) prefs.putUChar("n", 0);
    prefs.end();
    return;
  }
  if (n < 250) n++;
  if (n >= QUICK_BOOT_RESET) {
    prefs.putUChar("n", 0);
    prefs.end();
    Serial.printf("[BOOT] 짧은 부팅이 %u번 이어짐(플러그 버튼 5번 신호) — 설정값을 지운다\n", (unsigned)n);
    eraseSettings();
    return;
  }
  prefs.putUChar("n", n);
  prefs.end();
  if (n > 1) Serial.printf("[BOOT] 짧은 부팅 %u번째 (%u번이면 설정값을 지움)\n", (unsigned)n, (unsigned)QUICK_BOOT_RESET);
#endif
}

void quickBootTick() {
#if QUICK_BOOT_RESET > 0
  if (quickBootCleared || millis() < QUICK_BOOT_SHORT_MS) return;
  quickBootCleared = true;
  prefs.begin("qboot", false);
  if (prefs.getUChar("n", 0) != 0) prefs.putUChar("n", 0);
  prefs.end();
#endif
}

void saveSettings() {
  prefs.begin("prov", false);
  prefs.putString("ssid", inSsid);
  prefs.putString("pass", inPass);
  prefs.putString("iid", instanceId);
  prefs.putString("bpw", brokerPw);
  prefs.putString("sn", DEVICE_SN);
  prefs.end();
}

// ── MQTT ─────────────────────────────────────────────────────────
void finishProvision();

bool mqttConnect() {
  if (MQTT_USE_TLS && !timeReady()) return false;   // 시계 전에는 인증서 검사가 실패한다
  if (!mqtt.connect(TOPIC_ROOT, instanceId.c_str(), brokerPw.c_str())) {
    Serial.printf("[MQTT] 접속 실패 state=%d (-2=서버/인증서, 4=계정, 5=권한)\n", mqtt.state());
    return false;
  }
  String filter = String(TOPIC_ROOT) + "/notify/#";
  if (!mqtt.subscribe(filter.c_str())) {
    Serial.println("[MQTT] 구독 실패 — 끊고 다시 시도");
    mqtt.disconnect();
    return false;
  }
  Serial.printf("[MQTT] 연결됨, 구독 %s\n", filter.c_str());
  return true;
}

void onMqtt(char* topic, uint8_t* payload, unsigned int len) {
  (void)payload; (void)len;
  size_t rl = strlen(TOPIC_ROOT);
  if (strncmp(topic, TOPIC_ROOT, rl) != 0) return;
  const char* rest = topic + rl;
  if (strcmp(rest, "/notify/ap_stop") == 0) {
    if (mode == Mode::Setup && step == Step::Waiting) finishProvision();
    return;
  }
  if (strcmp(rest, "/notify/erase") == 0) {
    Serial.println("[MQTT] 지우기 명령 — 설정값을 지우고 다시 시작한다(다음 부팅에 AP)");
    eraseSettings();
    delay(300);
    ESP.restart();
  }
#if PLUG_SETUP
  if (strcmp(rest, "/notify/plug_setup") == 0) {   // 0.1.6: 대시보드 '플러그 추가'
    Serial.println("[PLUG] 서버 명령(플러그 추가) — 곧 주변 플러그를 훑는다");
    plugWanted = true;
    plugReason = "server";
  }
#endif
}

// ── 등록 ─────────────────────────────────────────────────────────
void doRegister() {
  String url = String(API_BASE) + "/dev/provision/register";
  // 0.1.7(2026-12-02 사용자 결정): 현장 와이파이 이름·비밀번호도 함께 — 서버가 젯슨 엣지 서버에 넘긴다(https 로만 나감)
  String body = String("{\"code\":\"") + jsonEscape(inCode) + "\",\"sn\":\"" DEVICE_SN "\",\"wifi_ssid\":\"" +
                jsonEscape(inSsid) + "\",\"wifi_pass\":\"" + jsonEscape(inPass) + "\"}";
  WiFiClient plain;
  WiFiClientSecure secure;
  HTTPClient http;
  bool began;
  if (apiTls()) {
    secure.setCACert(MQTT_CA_PEM);   // 서버 인증서도 Let's Encrypt(ISRG 루트)
    began = http.begin(secure, url);
  } else {
    began = http.begin(plain, url);
  }
  if (!began) {
    regMessage = "API_BASE 주소를 확인하세요";
    step = Step::RegFailed;
    return;
  }
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(body);
  String resp = code > 0 ? http.getString() : String();
  http.end();

  if (code == 200) {
    instanceId = jsonGet(resp, "instance_id");
    brokerPw = jsonGet(resp, "broker_password");
    if (instanceId.length() == 0 || brokerPw.length() == 0) {
      regMessage = "서버 응답에 계정 정보가 없습니다";
      step = Step::RegFailed;
      return;
    }
    step = Step::Waiting;
    lastMqttTry = millis() - PROVISION_MQTT_RETRY_MS;   // 바로 한 번 시도
    Serial.printf("[SETUP] 등록됨 (인스턴스 %s). 같은 큐브 장치와 서버의 AP 정지 명령을 기다린다\n", instanceId.c_str());
    return;
  }
  String detail = jsonGet(resp, "detail");
  if (detail.length()) regMessage = detail;
  else if (code > 0) regMessage = "서버 오류 (HTTP " + String(code) + ")";
  else regMessage = "서버에 연결하지 못했습니다 (" + HTTPClient::errorToString(code) + ")";
  step = Step::RegFailed;
  Serial.printf("[SETUP] 등록 실패: %s\n", regMessage.c_str());
}

// 와이파이 이름과 등록 코드가 다 모이면 시작한다. 새로 시작할 때마다 10분 창도 새로 센다.
void startIfReady() {
  if (!canStart() || inSsid.length() == 0 || inCode.length() == 0) return;
  if (!netOk) {
    regMessage = "secrets.h 가 채워지지 않아 등록할 수 없습니다";
    step = Step::RegFailed;
    return;
  }
  regMessage = "";
  inputAt = millis();
  timerOn = true;
  WiFi.disconnect(false);   // 이전 시도 정리(AP 는 유지)
  WiFi.begin(inSsid.c_str(), inPass.length() ? inPass.c_str() : nullptr);
  configTime(0, 0, "pool.ntp.org", "time.google.com");
  joinAt = millis();
  step = Step::Joining;
  Serial.printf("[SETUP] '%s' 에 접속 시도, 코드 %s\n", inSsid.c_str(), inCode.c_str());
}

void finishProvision() {
  saveSettings();
  timerOn = false;
  step = Step::Done;
  doneAt = millis();
  Serial.println("[SETUP] 서버의 AP 정지 명령 — 설정값 저장, 곧 AP 를 끈다");
}

void closeAp() {
  dns.stop();
  web.stop();
  WiFi.softAPdisconnect(true);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false);
  mode = Mode::Run;
  retryDelay = RETRY_MIN_MS;
  nextTry = millis();
  Serial.printf("[SETUP] AP 끔 (설정값을 내준 횟수 %lu). 이제 저장된 설정으로 동작\n", (unsigned long)fetched);
#if PLUG_SETUP
  plugWanted = true;              // 0.1.6: 처음 설치 — 등록이 끝나면 바로 플러그를 본다
  plugReason = "registered";
#endif
}

void abortProvision() {
  timerOn = false;
  Serial.println("[SETUP] 10분 안에 등록이 끝나지 않았다 — 입력값을 버리고 AP 를 끈다. 전원을 다시 연결하면 다시 켜진다");
  mqtt.disconnect();
  inSsid = "";
  inPass = "";
  inCode = "";
  instanceId = "";
  brokerPw = "";
  step = Step::Failed;
  dns.stop();
  web.stop();
  WiFi.softAPdisconnect(true);
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  mode = Mode::Off;
}

// ── 설정 페이지 ──────────────────────────────────────────────────
void redirectHome() {
  web.sendHeader("Location", String("http://") + WiFi.softAPIP().toString() + "/", true);
  web.send(302, "text/plain", "");
}

void handleRoot() { web.send_P(200, "text/html; charset=utf-8", PAGE_HTML); }

void handleSave() {
  if (canStart()) {
    String s = web.arg("ssid");
    s.trim();
    if (s.length()) {
      inSsid = s;
      inPass = web.arg("pass");
    }
    String c = cleanCode(web.arg("code"));
    if (c.length()) inCode = c;
    startIfReady();
  }
  redirectHome();
}

// 대시보드 QR 링크: http://<AP 주소>/register?code=XXXX-XXXX
void handleRegister() {
  String c = cleanCode(web.arg("code"));
  if (c.length() && canStart()) {
    inCode = c;
    Serial.printf("[SETUP] QR 로 코드 받음 %s\n", c.c_str());
    startIfReady();
  }
  redirectHome();
}

void handleStatus() {
  const char* title = "";
  const char* level = "";
  String msg;
  switch (step) {
    case Step::Idle:
      if (inSsid.length() && !inCode.length()) {
        title = "등록 코드를 기다립니다";
        msg = "대시보드의 QR을 휴대폰 카메라로 스캔하거나 코드를 붙여 넣으세요.";
      } else if (!inSsid.length() && inCode.length()) {
        title = "와이파이 이름과 비밀번호를 넣어 주세요";
        msg = "등록 코드는 받았습니다.";
      } else {
        title = "와이파이와 등록 코드를 넣어 주세요";
      }
      break;
    case Step::Joining:
      title = "집 와이파이에 접속하는 중…";
      msg = "휴대폰 연결이 잠깐 끊겼다 다시 붙을 수 있습니다.";
      break;
    case Step::JoinFailed:
      title = "와이파이에 접속하지 못했습니다";
      level = "err";
      msg = "이름과 비밀번호를 확인해 다시 저장하세요. 2.4GHz 와이파이만 됩니다.";
      break;
    case Step::Registering:
      title = "서버에 등록하는 중…";
      break;
    case Step::RegFailed:
      title = "등록하지 못했습니다";
      level = "err";
      msg = regMessage;
      break;
    case Step::Waiting:
      title = "등록됨 — 큐브 장치들이 연결되기를 기다리는 중";
      level = "ok";
      msg = "모든 장치가 서버에 연결되면 이 와이파이는 자동으로 꺼집니다.";
      break;
    case Step::Done:
      title = "등록 완료";
      level = "ok";
      msg = "모든 장치가 연결되었습니다. 잠시 뒤 이 와이파이가 꺼집니다.";
      break;
    case Step::Failed:
      title = "등록 실패";
      level = "err";
      msg = "10분 안에 등록이 끝나지 않았습니다. 큐브 전원을 다시 연결하고 대시보드에서 코드를 새로 발급하세요.";
      break;
  }
  uint32_t remaining = 0;
  if (timerOn) {
    uint32_t el = millis() - inputAt;
    remaining = el < PROVISION_TIMEOUT_MS ? PROVISION_TIMEOUT_MS - el : 0;
  }
  String j = String("{\"sn\":\"" DEVICE_SN "\",\"fw\":\"" FW_VERSION "\",\"step\":\"") + stepName(step) +
             "\",\"title\":\"" + jsonEscape(title) + "\",\"level\":\"" + level +
             "\",\"message\":\"" + jsonEscape(msg) + "\",\"ssid\":\"" + jsonEscape(inSsid) +
             "\",\"code\":\"" + jsonEscape(inCode) + "\",\"remaining_ms\":" + String((unsigned long)remaining) + "}";
  web.sendHeader("Cache-Control", "no-store");
  web.send(200, "application/json; charset=utf-8", j);
}

// 주변 와이파이 찾기(비동기). 접속 중에는 스캔이 AP·접속을 흔들어 받지 않는다.
void handleScan() {
  if (!canStart()) {
    web.send(200, "application/json", "{\"running\":false,\"networks\":[]}");
    return;
  }
  int n = WiFi.scanComplete();
  if (n == WIFI_SCAN_FAILED) {
    WiFi.scanNetworks(true);
    web.send(200, "application/json", "{\"running\":true}");
    return;
  }
  if (n == WIFI_SCAN_RUNNING) {
    web.send(200, "application/json", "{\"running\":true}");
    return;
  }
  String j = "{\"running\":false,\"networks\":[";
  int added = 0;
  for (int i = 0; i < n && added < 20; i++) {
    String s = WiFi.SSID(i);
    if (s.length() == 0) continue;
    bool dup = false;
    for (int k = 0; k < i; k++) if (WiFi.SSID(k) == s) { dup = true; break; }
    if (dup) continue;
    if (added) j += ",";
    j += String("{\"ssid\":\"") + jsonEscape(s) + "\",\"rssi\":" + String(WiFi.RSSI(i)) +
         ",\"open\":" + (WiFi.encryptionType(i) == WIFI_AUTH_OPEN ? "true" : "false") + "}";
    added++;
  }
  j += "]}";
  WiFi.scanDelete();
  web.send(200, "application/json; charset=utf-8", j);
}

// 같은 큐브 보드가 설정값을 받아 가는 곳: GET /settings?sn=<보드 시리얼>
void handleSettings() {
  String sn = web.arg("sn");
  sn.trim();
  sn.toUpperCase();
  if (!belongsToCube(sn)) {
    web.send(403, "application/json; charset=utf-8", "{\"detail\":\"이 큐브의 장치가 아님\"}");
    return;
  }
  if (!(step == Step::Waiting || step == Step::Done)) {
    web.send(409, "application/json; charset=utf-8", "{\"detail\":\"아직 등록 전\"}");
    return;
  }
  fetched++;
  Serial.printf("[SETUP] %s 가 설정값을 받아 감\n", sn.c_str());
  String j = String("{\"wifi_ssid\":\"") + jsonEscape(inSsid) + "\",\"wifi_pass\":\"" + jsonEscape(inPass) +
             "\",\"instance_id\":\"" + jsonEscape(instanceId) + "\",\"broker_password\":\"" + jsonEscape(brokerPw) + "\"}";
  web.sendHeader("Cache-Control", "no-store");
  web.send(200, "application/json; charset=utf-8", j);
}

// 휴대폰·PC 의 인터넷 확인 요청에 "인터넷 있음"으로 답해 캡티브 창을 띄우지 않는다(0.1.1, 2026-11-16 사용자 결정 "QR 을 입구로").
// 창이 뜨면 아이폰에서 QR 을 스캔하려고 창을 벗어날 때 연결이 끊긴다(취소 = 연결 해제, Apple 지원 문서 HT204497).
// 이제 입구는 대시보드 QR(http://192.168.4.1/register?code=…)이고, QR 없이 들어오려면 브라우저에서 192.168.4.1 을 연다.
// DNS 는 모든 이름을 이 보드로 돌리므로 아래 요청이 여기로 온다.
const char* const APPLE_HOSTS[] = {
  "captive.apple.com", "www.apple.com", "www.appleiphonecell.com", "www.itools.info",
  "www.ibook.info", "www.airport.us", "www.thinkdifferent.us",
};

bool answerConnectivityCheck() {
  String uri = web.uri();
  String host = web.hostHeader();
  host.toLowerCase();
  int colon = host.indexOf(':');
  if (colon >= 0) host.remove(colon);
  for (const char* h : APPLE_HOSTS) {
    if (host == h) {   // 아이폰·맥: 200 + 본문 "Success" 면 인터넷이 있다고 본다
      web.send(200, "text/html", "<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>");
      return true;
    }
  }
  if (uri == "/hotspot-detect.html" || uri == "/library/test/success.html") {
    web.send(200, "text/html", "<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>");
    return true;
  }
  if (uri == "/generate_204" || uri == "/gen_204") {   // 안드로이드: 빈 204
    web.send(204, "text/plain", "");
    return true;
  }
  if (uri == "/connecttest.txt") { web.send(200, "text/plain", "Microsoft Connect Test"); return true; }   // 윈도우
  if (uri == "/ncsi.txt") { web.send(200, "text/plain", "Microsoft NCSI"); return true; }
  return false;
}

// 인터넷 확인 요청이 아닌 모르는 경로(http 주소를 직접 연 경우 등)는 설정 페이지로
void handleNotFound() {
  if (answerConnectivityCheck()) return;
  redirectHome();
}

void startAp() {
  mode = Mode::Setup;
  step = Step::Idle;
  WiFi.mode(WIFI_AP_STA);
  WiFi.setAutoReconnect(true);
  WiFi.softAP(DEVICE_SN);   // 비밀번호 없음(§7 5-4)
  delay(100);
  IPAddress ip = WiFi.softAPIP();
  dns.setErrorReplyCode(DNSReplyCode::NoError);
  dns.start(53, "*", ip);
  web.on("/", HTTP_GET, handleRoot);
  web.on("/save", HTTP_POST, handleSave);
  web.on("/register", HTTP_GET, handleRegister);
  web.on("/status", HTTP_GET, handleStatus);
  web.on("/scan", HTTP_GET, handleScan);
  web.on("/settings", HTTP_GET, handleSettings);
  web.onNotFound(handleNotFound);
  web.begin();
  Serial.printf("[SETUP] 설정값 없음 → AP \"%s\" 열림 (%s, 비밀번호 없음)\n", DEVICE_SN, ip.toString().c_str());
}

// ── 플러그 첫 설정 (0.1.6, config.h PLUG_*) ─────────────────────────
// 2026-11-30 사용자 결정: 플러그 첫 설정은 "설정 보드로", 고르기 = "하나만 보이면 자동", 시작 = "전원이 켜지면 바로".
// 막는 함수라 훑고 설정하는 동안(최대 약 40초) 루프가 멈추고 집 와이파이·브로커에서 떨어진다.
// 플러그에는 Matter 끄기·브로커·집 와이파이·재부팅만 넣는다. 나머지(스크립트·기기 암호·스위치·플러그 AP 끄기)는
// 플러그가 브로커에 붙은 뒤 네이버 plug-agent 가 MQTT 로 넣는다(팀 코드 provision 을 그대로 씀).
#if PLUG_SETUP
bool startsWithNoCase(const String& s, const char* pre) {
  size_t n = strlen(pre);
  if (s.length() < n) return false;
  for (size_t i = 0; i < n; i++)
    if (tolower((unsigned char)s[i]) != tolower((unsigned char)pre[i])) return false;
  return true;
}

// key 뒤 부분 — 응답 맨 앞의 "id":1(숫자)을 건너뛰고 "result" 안의 값을 찾으려고 쓴다
String afterKey(const String& body, const char* key) {
  String needle = String("\"") + key + "\":";
  int i = body.indexOf(needle);
  return i < 0 ? String() : body.substring(i + needle.length());
}

// 플러그 공장 AP(게이트웨이 = 플러그)에 RPC 한 번. 성공 = HTTP 200, "result" 있음, "error" 없음.
// 실패 줄에는 응답 앞부분만 찍는다(보낸 값은 찍지 않는다 — 브로커·와이파이 비밀번호가 들어 있다).
bool plugRpc(const IPAddress& gw, const char* method, const String& params, String* out) {
  WiFiClient cli;
  HTTPClient http;
  String url = String("http://") + gw.toString() + "/rpc";
  if (!http.begin(cli, url)) return false;
  http.setTimeout(PLUG_HTTP_TIMEOUT_MS);
  http.addHeader("Content-Type", "application/json");
  String body = String("{\"id\":1,\"method\":\"") + method + "\",\"params\":" + (params.length() ? params : String("{}")) + "}";
  int code = http.POST(body);
  String resp = code > 0 ? http.getString() : String();
  http.end();
  if (out) *out = resp;
  bool ok = code == 200 && resp.indexOf("\"result\"") >= 0 && resp.indexOf("\"error\"") < 0;
  if (!ok) Serial.printf("[PLUG] %s 실패 (HTTP %d) %s\n", method, code, resp.substring(0, 120).c_str());
  return ok;
}

void plugFinish(const char* result, int found, const String& device, const String& detail) {
  plugResult = String("{\"result\":\"") + result + "\",\"reason\":\"" + plugReason + "\",\"found\":" + String(found) +
               ",\"device\":\"" + jsonEscape(device) + "\",\"detail\":\"" + jsonEscape(detail) +
               "\",\"fw\":\"" FW_VERSION "\"}";
  plugResultPending = true;
  Serial.printf("[PLUG] 결과 %s (보인 플러그 %d, 기기 %s) %s\n", result, found,
                device.length() ? device.c_str() : "-", detail.c_str());
}

void plugPublishResult() {
  String t = String(TOPIC_ROOT) + "/plug_setup";
  if (mqtt.publish(t.c_str(), plugResult.c_str())) plugResultPending = false;
}

// 훑기 → (딱 하나면) 붙기 → 공장 상태 확인 → 브로커·와이파이 넣기 → 재부팅. 결과는 plugFinish 한 번.
void plugSetupOnce() {
  int n = WiFi.scanNetworks(false, false, false, PLUG_SCAN_MS_PER_CHAN);
  if (n < 0) {
    plugFinish("scan_failed", 0, "", "와이파이 훑기 실패");
    return;
  }
  String names[8];                // 서로 다른 플러그 와이파이 이름(이름 끝 = 기기마다 다름)
  int found = 0;
  for (int i = 0; i < n; i++) {
    String s = WiFi.SSID(i);
    if (WiFi.encryptionType(i) != WIFI_AUTH_OPEN || !startsWithNoCase(s, PLUG_AP_PREFIX)) continue;
    bool dup = false;             // 같은 이름이 두 번 보이면 하나로
    for (int k = 0; k < found && k < 8; k++) if (names[k] == s) { dup = true; break; }
    if (dup) continue;
    if (found < 8) names[found] = s;
    found++;
  }
  WiFi.scanDelete();
  String ssid = found ? names[0] : String();
  if (found == 0) {
    plugFinish("none", 0, "", "주변에 공장 상태 플러그 와이파이가 없음");
    return;
  }
  if (found > 1) {
    plugFinish("many", found, "", "플러그 와이파이가 여러 개라 설정하지 않음");
    return;
  }

  Serial.printf("[PLUG] 플러그 와이파이 \"%s\" 하나 보임 — 붙어서 공장 상태인지 읽어 본다\n", ssid.c_str());
  WiFi.begin(ssid.c_str());
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < PLUG_JOIN_TIMEOUT_MS) delay(100);
  if (WiFi.status() != WL_CONNECTED) {
    plugFinish("join_failed", 1, "", ssid);
    return;
  }
  IPAddress gw = WiFi.gatewayIP();

  String resp;
  if (!plugRpc(gw, "Shelly.GetDeviceInfo", "", &resp)) {
    plugFinish("rpc_failed", 1, "", "Shelly.GetDeviceInfo");
    return;
  }
  String res = afterKey(resp, "result");
  String dev = jsonGet(res, "id");
  if (!startsWithNoCase(dev, PLUG_ID_PREFIX)) {
    plugFinish("not_plug", 1, dev, "큐브 전원 플러그 기종이 아님");
    return;
  }
  if (res.indexOf("\"auth_en\":true") >= 0 || res.indexOf("\"auth_en\": true") >= 0) {
    plugFinish("not_factory", 1, dev, "기기 암호가 걸려 있음(이미 설정된 플러그)");
    return;
  }
  if (!plugRpc(gw, "WiFi.GetConfig", "", &resp)) {
    plugFinish("rpc_failed", 1, dev, "WiFi.GetConfig");
    return;
  }
  if (jsonGet(afterKey(resp, "sta"), "ssid").length()) {
    plugFinish("not_factory", 1, dev, "와이파이 설정이 이미 있음(이미 설정된 플러그)");
    return;
  }

  // 공장 상태 — 쓰기 시작. 순서는 팀 provision 과 같게 Matter 를 먼저 끈다(없는 기종이면 실패해도 계속).
  Serial.printf("[PLUG] %s 는 공장 상태 — 브로커·집 와이파이를 넣는다\n", dev.c_str());
  plugRpc(gw, "Matter.SetConfig", "{\"config\":{\"enable\":false}}", nullptr);

  // 팀 코드 provision.mqtt_config 와 같은 값: 계정 = 인스턴스 ID, 토픽 = device/<앱>/<큐브>/plug
  String mq = String("{\"config\":{\"enable\":true,\"server\":\"") + jsonEscape(MQTT_HOST) + ":" + String(MQTT_PORT) +
              "\",\"client_id\":\"" + jsonEscape(instanceId + "-" + cubeSn + "-plug") +
              "\",\"user\":\"" + jsonEscape(instanceId) + "\",\"pass\":\"" + jsonEscape(brokerPw) +
              "\",\"ssl_ca\":" + (MQTT_USE_TLS ? "\"ca.pem\"" : "null") +
              ",\"topic_prefix\":\"device/" DEVICE_NAME "/" + jsonEscape(cubeSn) + "/plug\"" +
              ",\"rpc_ntf\":true,\"status_ntf\":true,\"enable_control\":true}}";
  if (!plugRpc(gw, "MQTT.SetConfig", mq, nullptr)) {
    plugFinish("rpc_failed", 1, dev, "MQTT.SetConfig");
    return;
  }

  String wf = String("{\"config\":{\"sta\":{\"ssid\":\"") + jsonEscape(inSsid) + "\"";
  if (inPass.length()) wf += String(",\"pass\":\"") + jsonEscape(inPass) + "\",\"is_open\":false";
  else wf += ",\"is_open\":true";
  wf += ",\"enable\":true}}}";
  if (!plugRpc(gw, "WiFi.SetConfig", wf, nullptr)) {
    plugFinish("rpc_failed", 1, dev, "WiFi.SetConfig");
    return;
  }

  plugRpc(gw, "Shelly.Reboot", "", nullptr);   // 재부팅 응답은 못 받을 수도 있다
  plugFinish("ok", 1, dev, "브로커·집 와이파이를 넣고 재부팅시킴 — 나머지는 서버가 넣는다");
}

void plugSetupRun() {
  plugWanted = false;
  Serial.printf("[PLUG] 주변 플러그 훑기 (%s) — 잠시 집 와이파이·브로커에서 떨어진다\n", plugReason);
  if (mqtt.connected()) mqtt.disconnect();
  WiFi.disconnect(false);
  joining = false;
  delay(200);
  WiFi.mode(WIFI_STA);
  plugSetupOnce();
  WiFi.disconnect(false);         // 플러그 AP 에서 떨어진다
  delay(200);
  retryDelay = RETRY_MIN_MS;      // 집 와이파이로 바로 다시
  nextTry = millis();
  Serial.println("[PLUG] 집 와이파이로 돌아간다");
}
#endif

// ── 동작 ─────────────────────────────────────────────────────────
void setupTick() {
  dns.processNextRequest();
  web.handleClient();
  uint32_t now = millis();
  switch (step) {
    case Step::Joining:
      if (WiFi.status() == WL_CONNECTED) {
        Serial.printf("[SETUP] 와이파이 연결됨 %s, 채널 %d\n", WiFi.localIP().toString().c_str(), (int)WiFi.channel());
        step = Step::Registering;
        regWaitAt = now;
      } else if (now - joinAt > WIFI_JOIN_TIMEOUT_MS) {
        WiFi.disconnect(false);
        step = Step::JoinFailed;
        Serial.println("[SETUP] 와이파이 접속 실패 — 페이지에서 다시 입력을 기다린다");
      }
      break;
    case Step::Registering:
      if (apiTls() && !timeReady() && now - regWaitAt < TIME_WAIT_MS) break;   // https 는 시계부터
      doRegister();
      break;
    case Step::Waiting:
      if (WiFi.status() != WL_CONNECTED) break;   // 자동 재접속을 기다린다
      if (mqtt.connected()) mqtt.loop();
      else if (now - lastMqttTry >= PROVISION_MQTT_RETRY_MS) {
        lastMqttTry = now;
        mqttConnect();
      }
      break;
    case Step::Done:
      mqtt.loop();
      if (now - doneAt >= DONE_NOTICE_MS) closeAp();
      break;
    default:
      break;
  }
  if (timerOn && mode == Mode::Setup && step != Step::Done && millis() - inputAt >= PROVISION_TIMEOUT_MS) abortProvision();
}

void backoff(const char* what) {
  nextTry = millis() + retryDelay;
  Serial.printf("[NET] %s 접속 실패 — %lu초 뒤 다시\n", what, (unsigned long)(retryDelay / 1000));
  retryDelay = (retryDelay >= RETRY_MAX_MS / 2) ? RETRY_MAX_MS : retryDelay * 2;
}

void runTick() {
  uint32_t now = millis();
  if (WiFi.status() != WL_CONNECTED) {
    if (mqtt.connected()) mqtt.disconnect();
    if (joining) {
      if (now - joinAt > WIFI_JOIN_TIMEOUT_MS) {
        joining = false;
        WiFi.disconnect(false);
        backoff("와이파이");
      }
      return;
    }
    if ((int32_t)(now - nextTry) >= 0) {
      WiFi.begin(inSsid.c_str(), inPass.length() ? inPass.c_str() : nullptr);
      joinAt = now;
      joining = true;
    }
    return;
  }
  joining = false;
  if (mqtt.connected()) {
    mqtt.loop();
#if PLUG_SETUP
    if (plugResultPending) plugPublishResult();   // 0.1.6: 플러그 첫 설정 결과를 한 번 알린다
#endif
    return;
  }
  if ((int32_t)(now - nextTry) < 0) return;
  if (MQTT_USE_TLS && !timeReady()) return;   // 시계를 기다린다
  if (mqttConnect()) retryDelay = RETRY_MIN_MS;
  else backoff("브로커");
}

// ── LAN 원격 업로드 (0.1.3, 0.1.4) ────────────────────────────────
// 같은 Wi-Fi 의 아두이노 IDE 가 네트워크 포트("cube-<SN> at <IP>")로 새 판을 올린다. 루프마다 handle().
// 켜는 때: 0.1.3 = 동작 모드(저장된 설정으로 집 와이파이에 붙음)만 → 0.1.4 (2026-11-19 사용자 결정 "AP에서도 되게",
// 설정 보드만) = 설정 모드(AP 열림)에서도. AP 에 붙은 PC 에서 192.168.4.1 로 올릴 수 있다. 꺼짐 모드는 와이파이가
// 꺼져 있어 안 된다. 전송 중에는 루프가 멈추므로 MQTT keepalive 를 진행 콜백에서 1초마다 대신 돌린다.
// 실패하면 지금 판으로 계속 동작한다.
char otaState[16] = "off";   // off | ready | active | uploading | error:N
bool otaStarted = false;
uint32_t otaLastLoopMs = 0;

void otaSetup() {
#if ENABLE_LAN_OTA
  if (placeholder(OTA_PASSWORD) || strstr(OTA_PASSWORD, "OTA_비밀번호") != nullptr) {
    Serial.println("[OTA] secrets.h 의 OTA_PASSWORD 가 비어 있어 LAN 업로드를 켜지 않는다");
    return;
  }
  static char host[40];
  snprintf(host, sizeof(host), "%s%s", OTA_HOSTNAME_PREFIX, DEVICE_SN);
  ArduinoOTA.setHostname(host);
  ArduinoOTA.setPort(OTA_PORT);
  ArduinoOTA.setPassword(OTA_PASSWORD);
  ArduinoOTA.setRebootOnSuccess(true);
  ArduinoOTA.onStart([]() {
    strlcpy(otaState, "uploading", sizeof(otaState));
    Serial.printf("\n[OTA] 업로드 시작 (%s)\n", ArduinoOTA.getCommand() == U_FLASH ? "펌웨어" : "파일시스템");
    otaLastLoopMs = millis();
  });
  ArduinoOTA.onProgress([](unsigned int done, unsigned int total) {
    static uint8_t lastPct = 255;
    const uint8_t pct = total ? (uint8_t)(done * 100UL / total) : 0;
    if (pct != lastPct && pct % 10 == 0) { Serial.printf("[OTA] %u%% (%u/%u B)\n", pct, done, total); lastPct = pct; }
    if (millis() - otaLastLoopMs >= 1000) { otaLastLoopMs = millis(); if (mqtt.connected()) mqtt.loop(); }
  });
  ArduinoOTA.onEnd([]() { Serial.println("[OTA] 전송 완료 — 검증 뒤 다시 시작"); });
  ArduinoOTA.onError([](ota_error_t e) {
    snprintf(otaState, sizeof(otaState), "error:%u", (unsigned)e);
    const char* why = e == OTA_AUTH_ERROR ? "인증 실패(비밀번호)" : e == OTA_BEGIN_ERROR ? "시작 실패(분할표·공간 — Minimal SPIFFS 인지 확인)" :
                      e == OTA_CONNECT_ERROR ? "연결 실패" : e == OTA_RECEIVE_ERROR ? "수신 실패(Wi-Fi 끊김?)" :
                      e == OTA_END_ERROR ? "마무리 실패(이미지 검증)" : "알 수 없음";
    Serial.printf("[OTA] 실패: %s — 지금 판으로 계속 동작\n", why);
  });
  strlcpy(otaState, "ready", sizeof(otaState));
  Serial.printf("[OTA] LAN 업로드 준비: 호스트 %s, 포트 %u (AP 를 열거나 집 와이파이에 붙으면 켜짐)\n", host, (unsigned)OTA_PORT);
#endif
}

void otaTick() {
#if ENABLE_LAN_OTA
  if (strcmp(otaState, "off") == 0) return;
  if (mode == Mode::Off) return;   // 와이파이가 꺼져 있다
  if (!otaStarted) {
    // 설정 모드 = AP 가 열려 있으면 바로, 동작 모드 = 집 와이파이에 붙은 뒤
    if (mode == Mode::Run && WiFi.status() != WL_CONNECTED) return;
    ArduinoOTA.begin();   // 모든 접속 쪽(AP·집 와이파이)에서 받는다. mDNS 등록 포함
    otaStarted = true;
    strlcpy(otaState, "active", sizeof(otaState));
    if (mode == Mode::Setup)
      Serial.printf("[OTA] 켜짐(AP): %s.local / %s:%u — PC 를 와이파이 %s 에 붙여 올린다\n",
                    ArduinoOTA.getHostname().c_str(), WiFi.softAPIP().toString().c_str(), (unsigned)OTA_PORT, DEVICE_SN);
    else
      Serial.printf("[OTA] 켜짐: %s.local / %s:%u\n", ArduinoOTA.getHostname().c_str(),
                    WiFi.localIP().toString().c_str(), (unsigned)OTA_PORT);
    return;
  }
  ArduinoOTA.handle();
#endif
}

void printStatus() {
  const char* m = mode == Mode::Setup ? "설정(AP 열림)" : mode == Mode::Run ? "동작(저장된 설정)" : "꺼짐(전원 재연결 대기)";
  Serial.println("── 설정 보드 ───────────────────────────────");
  Serial.printf("  펌웨어 %s | 시리얼 %s | 큐브 %s\n", FW_VERSION, DEVICE_SN, cubeSn.c_str());
  Serial.printf("  모드 %s | 단계 %s\n", m, stepName(step));
  Serial.printf("  와이파이 %s %s | 브로커 %s\n", WiFi.status() == WL_CONNECTED ? "연결됨" : "끊김",
                inSsid.c_str(), mqtt.connected() ? "연결됨" : "끊김");
  if (timerOn) Serial.printf("  남은 시간 %lu초\n", (unsigned long)((PROVISION_TIMEOUT_MS - (millis() - inputAt)) / 1000));
  if (regMessage.length()) Serial.printf("  등록 메시지 %s\n", regMessage.c_str());
  Serial.printf("  설정값을 내준 횟수 %lu | 힙 여유 %u B | 원격 업로드 %s\n", (unsigned long)fetched,
                (unsigned)ESP.getFreeHeap(), otaState);
#if PLUG_SETUP
  Serial.printf("  플러그 첫 설정 %s | 마지막 결과 %s%s\n", plugWanted ? "대기 중" : "-",
                plugResult.length() ? plugResult.c_str() : "없음", plugResultPending ? " (서버에 아직 못 보냄)" : "");
#endif
  Serial.println("──────────────────────────────────────────");
}

void setup() {
  Serial.begin(115200);
  quickBootCheck();   // 0.1.5: 짧게 켜진 전원(2초) 안에 횟수를 적어야 하므로 맨 먼저
  delay(200);
  Serial.printf("\n[BOOT] %s %s\n", FW_VERSION, DEVICE_SN);

  cubeSn = DEVICE_SN;
  if (cubeSn.endsWith("-AP")) cubeSn.remove(cubeSn.length() - 3);
  else Serial.println("[경고] DEVICE_SN 이 <큐브>-AP 꼴이 아니다 — 같은 큐브 판별이 틀어진다");

  netOk = !placeholder(API_BASE) && !placeholder(MQTT_HOST);
  if (!netOk) Serial.println("★ secrets.h 의 API_BASE·MQTT_HOST 를 먼저 채우세요. AP 는 열지만 등록은 할 수 없습니다. ★");

  if (MQTT_USE_TLS) {
    secureMqtt.setCACert(MQTT_CA_PEM);
    mqtt.setClient(secureMqtt);
  } else {
    mqtt.setClient(plainMqtt);
  }
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMqtt);
  mqtt.setKeepAlive(MQTT_KEEPALIVE_S);
  mqtt.setSocketTimeout(MQTT_SOCKET_S);
  mqtt.setBufferSize(MQTT_BUF);

  if (loadSaved()) {
    mode = Mode::Run;
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(false);   // 재시도 간격은 runTick 이 정한다
    configTime(0, 0, "pool.ntp.org", "time.google.com");
    nextTry = millis();
    Serial.printf("[BOOT] 저장된 설정으로 '%s' 에 접속한다 — AP 는 열지 않는다\n", inSsid.c_str());
#if PLUG_SETUP
    plugWanted = true;            // 0.1.6: 전원이 켜지면 주변 플러그부터 본다(짧은 부팅 창이 지난 뒤)
    plugReason = "boot";
#endif
  } else {
    startAp();
  }
  otaSetup();   // 0.1.3: 켜는 것은 동작 모드에서 집 와이파이에 붙은 뒤(otaTick)
}

void loop() {
  if (Serial.available()) {
    int c = Serial.read();
    if (c == 's' || c == 'S') printStatus();
#if PLUG_SETUP
    if (c == 'p' || c == 'P') { plugWanted = true; plugReason = "serial"; }
#endif
  }
  otaTick();
  quickBootTick();
#if PLUG_SETUP
  // 0.1.6: 플러그 훑기는 동작 모드에서만. 부팅 직후에는 짧은 부팅 창(플러그 버튼 5번 신호)이 지나기를 기다리고,
  // 그동안은 집 와이파이에 붙지 않는다(곧 떨어질 접속을 만들지 않으려고).
  if (plugWanted && mode == Mode::Run && strcmp(otaState, "uploading") != 0) {
    if (millis() >= QUICK_BOOT_SHORT_MS) plugSetupRun();
    else { delay(2); return; }
  }
#endif
  switch (mode) {
    case Mode::Setup: setupTick(); break;
    case Mode::Run: runTick(); break;
    case Mode::Off: delay(50); break;
  }
  delay(2);
}
