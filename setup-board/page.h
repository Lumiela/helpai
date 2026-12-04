#ifndef PAGE_H
#define PAGE_H

// 설정 페이지(192.168.4.1) — 와이파이 이름·비밀번호·등록 코드를 받는다.
// 0.1.1 부터 캡티브 창을 띄우지 않는다. 휴대폰을 설정 보드 AP 에 연결한 뒤 대시보드 QR 을 카메라로
// 스캔하면 /register?code=… 링크로 코드가 채워진 채 이 페이지가 열린다(2026-11-16 "QR 을 입구로").
// 상태는 /status 를 2초마다 읽어 보여 준다.
// 등록 제한 시간이 지나면 AP 가 꺼져 /status 를 못 읽으므로, 남은 시간을 페이지가 직접 세다가
// 0 이 되면 실패 안내를 띄운다(§7 5-6 "설정 페이지에 재시도 알림").

static const char PAGE_HTML[] PROGMEM = R"HTML(<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>스마트큐브 설정</title>
<style>
body{font-family:system-ui,sans-serif;margin:0;padding:16px;background:#f6f7f4;color:#1d2a1f}
h1{font-size:1.25rem;margin:0 0 4px}
.sub{color:#5b6b5e;margin:0 0 16px;font-size:.9rem}
form,.box{background:#fff;border:1px solid #d7e0d4;border-radius:10px;padding:14px;margin:0 0 14px}
label{display:block;font-weight:600;margin:12px 0 4px}
input{width:100%;box-sizing:border-box;font-size:1rem;padding:10px;border:1px solid #b9c7b5;border-radius:8px}
button{font-size:1rem;padding:10px 14px;border:0;border-radius:8px;background:#2f5d34;color:#fff;margin-top:14px}
button.sec{background:#e4ebe2;color:#1d2a1f;margin-top:8px;font-size:.9rem;padding:8px 12px}
.note{font-size:.85rem;color:#5b6b5e;margin:8px 0 0}
#st{font-weight:600}
.err{color:#b3261e}.ok{color:#2f5d34}
#nets{list-style:none;padding:0;margin:6px 0 0}
#nets li{padding:9px 6px;border-bottom:1px solid #eef1ec;cursor:pointer}
</style></head><body>
<h1>스마트큐브 설정</h1>
<p class="sub" id="dev">설정 보드</p>
<div class="box"><div id="st">상태를 읽는 중…</div><div id="msg" class="note"></div><div id="left" class="note"></div></div>
<form method="post" action="/save">
<label for="s">집 와이파이 이름</label>
<input id="s" name="ssid" autocomplete="off" autocapitalize="off" required>
<button type="button" class="sec" id="scan">주변 와이파이 찾기</button>
<ul id="nets"></ul>
<label for="p">와이파이 비밀번호</label>
<input id="p" name="pass" type="password" autocomplete="off">
<label for="c">등록 코드</label>
<input id="c" name="code" autocomplete="off" autocapitalize="characters" placeholder="예: K7MP-Q4XD">
<p class="note">대시보드의 QR을 휴대폰 카메라로 스캔하면 코드가 채워진 채로 이 페이지가 열립니다. 2.4GHz 와이파이만 됩니다.</p>
<button type="submit">저장하고 연결</button>
</form>
<script>
var deadline=0,stopped=false;
function $(i){return document.getElementById(i)}
function show(d){
  $('dev').textContent=d.sn+' 설정 보드 · '+d.fw;
  $('st').textContent=d.title;$('st').className=d.level;$('msg').textContent=d.message||'';
  if(d.code&&!$('c').value)$('c').value=d.code;
  if(d.ssid&&!$('s').value)$('s').value=d.ssid;
  deadline=d.remaining_ms>0?Date.now()+d.remaining_ms:0;
}
function poll(){
  if(stopped)return;
  fetch('/status',{cache:'no-store'}).then(function(r){return r.json()}).then(show).catch(function(){});
}
function clock(){
  if(!deadline){$('left').textContent='';return}
  var ms=deadline-Date.now();
  if(ms<=0){
    stopped=true;deadline=0;
    $('st').textContent='등록 실패';$('st').className='err';
    $('msg').textContent='10분 안에 등록이 끝나지 않아 설정 와이파이를 껐습니다. 큐브 전원을 다시 연결하고 대시보드에서 등록 코드를 새로 발급하세요.';
    $('left').textContent='';return;
  }
  var s=Math.ceil(ms/1000);
  $('left').textContent='남은 시간 '+Math.floor(s/60)+':'+('0'+s%60).slice(-2);
}
$('scan').onclick=function(){
  $('nets').innerHTML='<li>찾는 중…</li>';
  var tries=0;
  (function ask(){
    fetch('/scan',{cache:'no-store'}).then(function(r){return r.json()}).then(function(d){
      if(d.running&&tries++<15){setTimeout(ask,1000);return}
      var ul=$('nets');ul.innerHTML='';
      (d.networks||[]).forEach(function(n){
        var li=document.createElement('li');li.textContent=n.ssid+' ('+n.rssi+' dBm'+(n.open?', 비밀번호 없음':'')+')';
        li.onclick=function(){$('s').value=n.ssid;ul.innerHTML='';$('p').focus()};ul.appendChild(li);
      });
      if(!ul.firstChild)ul.innerHTML='<li>찾지 못했습니다. 이름을 직접 입력하세요.</li>';
    }).catch(function(){$('nets').innerHTML='<li>찾지 못했습니다. 이름을 직접 입력하세요.</li>'});
  })();
};
poll();setInterval(poll,2000);setInterval(clock,1000);
</script>
</body></html>
)HTML";

#endif
