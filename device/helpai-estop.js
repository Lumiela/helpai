// helpai-estop — Shelly Plug M Gen3 긴급 정지 래치 (docs/00_설계.md §4-1-1)
// SCRIPT_VER 3
//
// · 래치(긴급 정지)는 KVS "estop" 에 남아 재부팅·정전 뒤에도 유지된다.
// · 래치 중에는 누가·어느 경로로 켜든(버튼·LAN·MQTT·앱) 다시 끈다.
// · 네트워크 상태는 보지 않는다 — 연결이 끊겨도 아무것도 끄지 않는다(설계 C5).
// · plug-agent 가 Script.Eval 로 estop() · release() · state() 를 부른다. **코드는 늘 이 고정 문자열**이다.
//   누른 사람(estop_by)은 agent 가 KVS 에 따로 쓴다 — 사람이 입력한 글자가 코드에 들어가지 않는다.
//   (v2 는 by 를 문자열 리터럴로 넣었는데, 한글을 \u 이스케이프로 넣으면 이 엔진이 syntax_error 를 내고
//    스크립트가 멈췄다 — 2026-11-28 실기 확인 단계 C)
// · 이 파일의 SCRIPT_VER 줄을 agent 가 읽어 KVS "script_ver" 와 비교한다. 고치면 올린다.

let SCRIPT_VER = 3;
let LED_LATCH = true;      // 래치 중 LED 빨강 (PLUGS_UI). V12 실기 확인 전까지 켜 둠
let ESTOP = false;
let READY = false;         // KVS 를 읽기 전에는 상태 처리기에서 판단하지 않는다

function kvSet(k, v) {
  Shelly.call("KVS.Set", {key: k, value: v});
}

function relayOff() {
  Shelly.call("Switch.Set", {id: 0, on: false});
}

function ledLatch(on) {
  if (!LED_LATCH) return;
  if (on) {
    Shelly.call("PLUGS_UI.SetConfig", {config: {leds: {
      mode: "switch",
      colors: {"switch:0": {off: {rgb: [100, 0, 0], brightness: 100},
                            on: {rgb: [100, 0, 0], brightness: 100}}}
    }}});
  } else {
    Shelly.call("PLUGS_UI.SetConfig", {config: {leds: {mode: "power"}}});
  }
}

function nowUnix() {
  let s = Shelly.getComponentStatus("sys");
  return (s && s.unixtime) ? s.unixtime : null;   // SNTP 가 안 되면 null (인터넷 없는 현장)
}

function estop() {
  ESTOP = true;
  relayOff();                // 끄기를 먼저 — 저장(KVS)보다 앞선다
  kvSet("estop", "1");
  kvSet("estop_at", JSON.stringify(nowUnix()));
  ledLatch(true);
  Shelly.emitEvent("estop", {latched: true});
  return "ok";
}

function release() {
  ESTOP = false;
  kvSet("estop", "0");
  kvSet("estop_at", JSON.stringify(nowUnix()));
  ledLatch(false);
  Shelly.emitEvent("estop", {latched: false});
  return "ok";               // 해제만 한다. 다시 켜는 것은 사람이 따로(Switch.Set)
}

function state() {
  return JSON.stringify({estop: ESTOP, ready: READY, ver: SCRIPT_VER});
}

Shelly.call("KVS.Get", {key: "estop"}, function (r, err) {
  ESTOP = !err && !!r && r.value === "1";
  READY = true;
  if (ESTOP) {
    relayOff();
    ledLatch(true);
  }
});

Shelly.addStatusHandler(function (e) {
  if (!READY || !ESTOP) return;
  if (e.component === "switch:0" && e.delta && e.delta.output === true) {
    relayOff();
    Shelly.emitEvent("estop_enforced", {source: e.delta.source || null});
  }
});
