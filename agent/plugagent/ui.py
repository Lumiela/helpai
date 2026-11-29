# -*- coding: utf-8 -*-
"""LAN 화면 — 한 장짜리 HTML. 외부 자원 없음(인터넷 없이도 열린다)."""

PAGE = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>큐브 전원</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1c2430;--mute:#6b7685;--line:#dde2e8;--red:#c62828;--red-bg:#fdecea;--ok:#2e7d32;--warn:#b26a00}
@media (prefers-color-scheme:dark){:root{--bg:#12161c;--card:#1b212a;--ink:#e6eaf0;--mute:#94a0b0;--line:#2c3440;--red:#ef5350;--red-bg:#3a1f1f;--ok:#66bb6a;--warn:#ffb74d}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Malgun Gothic",sans-serif}
header{display:flex;gap:12px;align-items:center;flex-wrap:wrap;padding:14px 16px;border-bottom:1px solid var(--line)}
h1{font-size:18px;margin:0;flex:1}input{font:inherit;padding:6px 8px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--ink)}
main{padding:16px;display:grid;gap:14px;grid-template-columns:repeat(auto-fill,minmax(300px,1fr))}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.card.latched{border-color:var(--red);background:var(--red-bg)}
.row{display:flex;justify-content:space-between;gap:8px}.mute{color:var(--mute)}
.big{font-size:20px;font-weight:600}.btns{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
button{font:inherit;padding:8px 12px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--ink);cursor:pointer}
button.stop{background:var(--red);border-color:var(--red);color:#fff;font-weight:600}
button:disabled{opacity:.45;cursor:default}
.tag{font-size:12px;padding:1px 6px;border-radius:4px;border:1px solid var(--line)}
.err{color:var(--red)}.okc{color:var(--ok)}.warn{color:var(--warn)}
section{padding:0 16px 16px}section h2{font-size:15px;margin:8px 0}
table{width:100%;border-collapse:collapse;font-size:13px}td{border-top:1px solid var(--line);padding:4px 6px;vertical-align:top}
#msg{padding:0 16px;min-height:1.5em}
</style></head><body>
<header><h1>큐브 전원 · 긴급 정지</h1>
<label>이름 <input id="who" size="8" placeholder="누른 사람"></label>
<label>키 <input id="key" type="password" size="14"></label></header>
<div id="msg"></div>
<main id="plugs"><div class="mute">불러오는 중…</div></main>
<section><h2>Laya 경보</h2><div id="alerts" class="mute">없음</div></section>
<section><h2>LAN 탐색 <button onclick="sweep()">다시 찾기</button></h2><div id="disc" class="mute">-</div></section>
<section><h2>공장 AP 자동 설정</h2><div id="ap" class="mute">-</div></section>
<section><h2>최근 기록</h2><table id="log"></table></section>
<script>
const $=s=>document.querySelector(s);
function store(k,v){try{if(v===undefined)return sessionStorage.getItem(k)||"";sessionStorage.setItem(k,v)}catch(e){return ""}}
$("#key").value=store("key");$("#who").value=store("who");
$("#key").onchange=e=>store("key",e.target.value);$("#who").onchange=e=>store("who",e.target.value);
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
async function api(path,body){
  const r=await fetch(path,{method:body?"POST":"GET",headers:{"X-Agent-Key":$("#key").value,"Content-Type":"application/json"},body:body?JSON.stringify(body):undefined});
  const j=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error(j.detail||("HTTP "+r.status));return j}
function say(t,bad){$("#msg").innerHTML='<span class="'+(bad?"err":"okc")+'">'+esc(t)+'</span>'}
function who(){const w=$("#who").value.trim();if(!w){say("이름을 넣어 주세요",true);throw new Error("no name")}return w}
async function act(cube,kind){
  try{
    const by=who();let body={by};
    if(kind==="estop"&&!confirm(cube+" 전원을 긴급 정지할까요? 해제 전까지 다시 켜지지 않습니다."))return;
    if(kind==="off"&&!confirm(cube+" 전원을 끌까요? 큐브 전체가 꺼집니다."))return;
    if(kind==="release"){const c=prompt("현장을 확인했다면 큐브 SN 을 그대로 입력하세요: "+cube);if(c===null)return;body.confirm=c}
    const r=await api("/plugs/"+cube+"/"+kind,body);say(cube+" "+kind+(r.ok?" 완료":" 확인 안 됨"),!r.ok);refresh()
  }catch(e){if(e.message!=="no name")say(e.message,true)}}
function card(p){
  const latched=p.estop===true;const on=p.output===true;
  let state=p.reachable===false?'<span class="err">연결 안 됨</span>':p.identity==="mismatch"?'<span class="err">기기 불일치</span>':
    latched?'<span class="err">긴급 정지 중</span>':on?(p.cube_power==="on_idle"?'<span class="warn">켜짐 · 전력 없음</span>':'<span class="okc">켜짐</span>'):p.output===false?'꺼짐':'?';
  const errs=(p.errors||[]).length?'<div class="err">보호 차단: '+esc(p.errors.join(", "))+'</div>':'';
  const scr=p.script_running===false?'<div class="warn">래치 스크립트 멈춤</div>':'';
  const cl=p.cloud?(p.cloud.link?(p.cloud.online===true?'클라우드 연결됨':p.cloud.online===false?'<span class="warn">클라우드 끊김</span>':'클라우드 ?'):'<span class="warn">agent 브로커 미접속</span>'):'클라우드 경로 없음';
  const via='<div class="mute">경로: '+(p.path==="lan"?'LAN':p.path==="mqtt"?'<span class="warn">MQTT(LAN 안 됨)</span>':'-')+' · '+cl+'</div>';
  const live=p.reachable&&p.identity!=="mismatch";
  return '<div class="card'+(latched?' latched':'')+'"><div class="row"><span class="big">'+esc(p.cube)+'</span><span class="tag">'+esc(p.mac||"")+'</span></div>'+
    '<div class="big">'+state+'</div><div class="mute">'+(p.apower!=null?esc(p.apower)+' W · ':'')+(p.voltage!=null?esc(p.voltage)+' V':'')+'</div>'+errs+scr+via+
    (p.error?'<div class="mute">'+esc(p.error)+'</div>':'')+
    '<div class="btns"><button class="stop" '+(live&&!latched?'':'disabled')+' onclick="act(\\''+p.cube+'\\',\\'estop\\')">긴급 정지</button>'+
    '<button '+(live&&latched?'':'disabled')+' onclick="act(\\''+p.cube+'\\',\\'release\\')">해제</button>'+
    '<button '+(live&&on?'':'disabled')+' onclick="act(\\''+p.cube+'\\',\\'off\\')">끄기</button>'+
    '<button '+(live&&!on&&!latched?'':'disabled')+' onclick="act(\\''+p.cube+'\\',\\'on\\')">켜기</button></div></div>'}
async function refresh(){
  try{
    const j=await api("/plugs");$("#plugs").innerHTML=j.plugs.map(card).join("")||'<div class="mute">허용 목록이 비어 있음</div>';
    const a=await api("/alerts");
    const WHY={power_off:"전원 꺼짐",latched:"긴급 정지 중",power_restored:"전원 복귀 직후",stale:"데이터 낡음(통신·전원)"};
    const sup=Object.entries(a.suppressed||{}).map(([c,w])=>esc(c)+': '+(WHY[w]||esc(w))).join(" · ");
    $("#alerts").innerHTML=!a.enabled?'꺼져 있음':(sup?'<div class="mute">경보 멈춤 — '+sup+'</div>':'')+(a.alerts.length?a.alerts.map(x=>
      x.kind==="stop_suggest"
        ?'<div class="card"><b>'+esc(x.cube)+'</b> <span class="err">센서·배선 이상 의심</span> · 확신 '+esc(x.confidence)+' · 규칙 판단 '+esc(x.baseline)+' <button class="stop" onclick="act(\\''+esc(x.cube)+'\\',\\'estop\\')">긴급 정지</button></div>'
        :'<div class="card"><b>'+esc(x.cube)+'</b> <span class="warn">식물 스트레스 심함 — 큐브 점검</span> · 확신 '+esc(x.confidence)+' · 규칙 판단 '+esc(x.baseline)+'</div>').join(""):(sup?'':'없음'));
    const d=await api("/discovery");
    $("#disc").innerHTML=!d.enabled?'꺼져 있음':
      '<div class="mute">망 '+esc(d.subnets.join(", "))+(d.missing.length?' · <span class="warn">못 찾음: '+esc(d.missing.join(", "))+'</span>':'')+'</div>'+
      (d.devices.length?'<table>'+d.devices.map(x=>'<tr><td>'+esc(x.mac)+'</td><td>'+esc(x.host)+'</td><td>'+esc(x.model||"")+'</td><td>'+
        (x.allowed?esc(x.cube):x.cube?'<span class="err">기종 다름</span>':'<span class="mute">허용 목록 밖</span>')+'</td><td>'+(x.auth_en===false?'<span class="warn">설정 전</span>':'')+'</td></tr>').join("")+'</table>':'');
    const ap=await api("/apsetup");
    const NAMES={pending:"대기",provisioned:"설정함 · LAN 기다림",done:"완료",gave_up:'<span class="err">포기</span>'};
    $("#ap").innerHTML=!ap.enabled?'꺼져 있음 (PROVISION_IFACE)':
      '<div class="mute">동글 '+esc(ap.iface)+(ap.error?' · <span class="err">'+esc(ap.error)+'</span>':'')+' · 주변 AP '+ap.aps.length+'</div><table>'+
      ap.plugs.map(x=>'<tr><td>'+esc(x.cube)+'</td><td>'+esc(x.mac)+'</td><td>'+(x.on_lan?'<span class="okc">LAN 에 있음</span>':(NAMES[x.state]||esc(x.state)))+
        '</td><td class="mute">'+esc(x.error||"")+'</td><td>'+(x.state==="gave_up"?'<button onclick="apRetry(\\''+esc(x.cube)+'\\')">다시 시도</button>':'')+'</td></tr>').join("")+'</table>';
    const l=await api("/log?limit=30");
    $("#log").innerHTML=l.items.map(r=>'<tr><td class="mute">'+esc(r.t)+'</td><td>'+esc(r.cube||"")+'</td><td>'+esc(r.event)+'</td><td>'+esc(r.by||"")+'</td><td>'+esc(r.result||r.errors||"")+'</td></tr>').join("")
  }catch(e){$("#plugs").innerHTML='<div class="err">'+esc(e.message)+'</div>'}}
async function sweep(){try{say("LAN 을 훑는 중…");const r=await api("/discovery/sweep",{});say("찾기 끝"+(r.changed.length?" · 주소 바뀜: "+r.changed.join(", "):""));refresh()}catch(e){say(e.message,true)}}
async function apRetry(cube){try{await api("/apsetup/"+cube+"/retry",{});say(cube+" 다시 시도");refresh()}catch(e){say(e.message,true)}}
refresh();setInterval(refresh,3000);
</script></body></html>
"""
