# 실기 확인 단계 B (클라우드 MQTT) — 담당자가 채운 verify\mqtt_request.env 로 바로 진행한다.
#
#   powershell -ExecutionPolicy Bypass -File verify\run_stage_b.ps1            (shelly plug 폴더에서)
#   -NoToggle : 플러그 전원을 껐다 켜는 이벤트 시험(B-2·B-3)을 건너뛴다(연결된 기기를 끄고 싶지 않을 때)
#
# 하는 일: 양식 검사 → paho 확인 → LAN 에서 플러그 찾기 → MQTT 설정 넣기(provision 다시) → 브로커 접속 확인(V3)
#          → MQTT 로 RPC(V4·V14) → 클라우드 메시지 받아 보기(V14·V5 B-3) → 결과를 verify\data\stage_b_*.log 에
# 비밀번호는 화면·기록에 찍지 않는다.
param([switch]$NoToggle)

$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = 1
$root   = Split-Path -Parent $PSScriptRoot
$verify = Join-Path $root "verify"
$agent  = Join-Path $root "agent"
$form   = Join-Path $verify "mqtt_request.env"
$plugsY = Join-Path $verify "data\plugs.yaml"
$stamp  = Get-Date -Format "yyyyMMdd-HHmmss"
$logf   = Join-Path $verify "data\stage_b_$stamp.log"

function Say($m)  { Write-Output $m; Add-Content -Path $logf -Value $m -Encoding UTF8 }
function Step($m) { Say ""; Say "===== $m" }
function Pa { & python -m plugagent --env $form --env (Join-Path $verify "verify.env") @args 2>&1 | ForEach-Object { "$_" } }

New-Item -ItemType Directory -Force (Join-Path $verify "data") | Out-Null
Set-Content -Path $logf -Value "stage B $stamp" -Encoding UTF8

# ── 1. 양식 검사 ──
Step "1. 양식 검사 ($form)"
if (-not (Test-Path $form)) { Say "양식 파일이 없다. 담당자가 채운 mqtt_request.env 를 verify\ 에 넣을 것"; exit 2 }
$f = @{}
foreach ($line in Get-Content $form -Encoding UTF8) {
  $t = $line.Trim()
  if ($t -eq "" -or $t.StartsWith("#") -or -not $t.Contains("=")) { continue }
  $k, $v = $t.Split("=", 2); $f[$k.Trim()] = $v.Trim()
}
$bad = @()
if ($f["IID"] -notmatch '^[a-z0-9][a-z0-9_-]{0,63}$') { $bad += "IID (예: i-3f9a2c1d)" }
if ([string]::IsNullOrEmpty($f["MQTT_PASSWORD"]))     { $bad += "MQTT_PASSWORD" }
if ($f["CUBE_SN"] -notmatch '^CUBE\d{3}$')            { $bad += "CUBE_SN (CUBE + 숫자 3자리)" }
if ($bad.Count -gt 0) { Say ("비어 있거나 형식이 틀린 칸: " + ($bad -join ", ")); exit 2 }
Say ("IID={0} · CUBE_SN={1} · 브로커 {2}:{3} · 비밀번호 {4}자(값은 표시 안 함)" -f $f["IID"], $f["CUBE_SN"], $f["MQTT_HOST"], $f["MQTT_PORT"], $f["MQTT_PASSWORD"].Length)
foreach ($q in "ANSWER_TEST_INSTANCE", "ANSWER_NO_ROTATE_DURING_TEST", "ANSWER_CAN_READ_BROKER_LOG") {
  $a = $f[$q]; if ([string]::IsNullOrEmpty($a)) { $a = "(답 없음)" }
  Say ("  {0} = {1}" -f $q, $a)
}
if ($f["ANSWER_NO_ROTATE_DURING_TEST"] -eq "no") { Say "  ⚠ 시험 중 비밀번호가 재발급될 수 있다 — 끊기면 이 스크립트를 다시 돌린다" }

# ── 2. paho ──
Step "2. paho-mqtt 확인"
& python -c "import paho.mqtt" 2>$null
if ($LASTEXITCODE -ne 0) { Say "paho-mqtt 가 없다:  pip install -r agent\requirements.txt  실행 뒤 다시"; exit 2 }
Say "있음"

Set-Location $agent

# ── 3. LAN 에서 플러그 찾기 · plugs.yaml 맞추기 ──
Step "3. LAN 에서 플러그 찾기"
$mac  = (Select-String -Path $plugsY -Pattern 'mac:\s*"?([0-9A-Fa-f]{12})' | Select-Object -First 1).Matches[0].Groups[1].Value.ToUpper()
$disc = (Pa discover) -join "`n"
$host_ = $null
try { $host_ = (($disc | ConvertFrom-Json).devices | Where-Object { $_.mac -eq $mac } | Select-Object -First 1).host } catch { }
if (-not $host_) { Say "LAN 에서 $mac 을 못 찾았다 — 플러그 전원·Wi-Fi 확인"; Say $disc; exit 3 }
$cube = $f["CUBE_SN"]
$y = "# 실기 확인용 허용 목록 (run_stage_b.ps1 이 고침 $stamp)`nplugs:`n  - mac: `"$mac`"`n    cube: $cube`n    host: $host_`n"
Set-Content -Path $plugsY -Value $y -Encoding UTF8
Say "플러그 $mac → $host_ · 큐브 $cube"

# ── 4. MQTT 설정 넣기 (provision 다시: 래치 상태는 지우지 않는다) ──
Step "4. provision (MQTT 설정 포함) — 재부팅 1번"
$p = (Pa provision --cube $cube --host $host_) -join "`n"
if ($p -match '"MQTT.SetConfig",\s*"ok"') { Say "MQTT.SetConfig ok" } else { Say "MQTT 설정이 안 들어갔다:"; Say $p; exit 4 }
if ($p -match '"rebooted": true') { Say "재부팅함" }

# ── 5. 브로커 접속 (V3) ──
Step "5. V3 플러그 → 브로커 접속 (최대 90초)"
$ok = $false
for ($i = 0; $i -lt 30; $i++) {
  Start-Sleep -Seconds 3
  $m = (Pa rpc --cube $cube MQTT.GetStatus) -join "`n"
  if ($m -match '"connected": true') { $ok = $true; break }
}
if ($ok) { Say ("V3 통과: connected=true ({0}초 안)" -f (($i + 1) * 3)) } else { Say "V3 실패: 90초 안에 접속 안 됨 →"; Say $m }

# ── 6. MQTT 로 RPC (V4 · V14) ──
Step "6. V4·V14 agent → 브로커 → 플러그 RPC"
function MqttRpc($label, $rest) {
  $r = (Pa rpc --cube $cube --via mqtt @rest) -join "`n"
  $src = "src 불일치/오류"; if ($r -match '"src_matches_mac": true') { $src = "src 일치" }
  $ms = "-"; if ($r -match '"ms": (\d+)') { $ms = $Matches[1] + " ms" }
  Say ("{0}: {1} · {2}" -f $label, $src, $ms)
  if ($src -ne "src 일치") { Say $r }
}
MqttRpc "Shelly.GetDeviceInfo" @("Shelly.GetDeviceInfo")
MqttRpc "Switch.GetStatus" @("Switch.GetStatus", "id=0")
$r = (Pa rpc --cube $cube --via mqtt --params-file ..\verify\script_state.json Script.Eval) -join "`n"
if ($r -match '"result": "(.+)"') { Say ("state() via MQTT: " + $Matches[1]) } else { Say $r }

# ── 7. 클라우드 메시지 받아 보기 (V14 · V5 B-3) ──
Step "7. watch 45초 — 토픽 형식 기록"
$watchOut = Join-Path $verify "data\stage_b_watch_$stamp.txt"
$job = Start-Job -ScriptBlock {
  param($agentDir, $formF, $envF, $c, $out)
  $env:PYTHONUTF8 = 1; Set-Location $agentDir
  & python -m plugagent --env $formF --env $envF watch --cube $c --seconds 45 2>&1 | ForEach-Object { "$_" } | Set-Content -Path $out -Encoding UTF8
} -ArgumentList $agent, $form, (Join-Path $verify "verify.env"), $cube, $watchOut
Start-Sleep -Seconds 10
if (-not $NoToggle) {
  Say "끄기 → 3초 → 켜기 (NotifyStatus)"
  Pa rpc --cube $cube Switch.Set id=0 on=false | Out-Null; Start-Sleep -Seconds 3
  Pa rpc --cube $cube Switch.Set id=0 on=true  | Out-Null; Start-Sleep -Seconds 4
  Say "긴급 정지 → 3초 → 해제 → 켜기 (NotifyEvent estop)"
  Pa rpc --cube $cube --params-file ..\verify\script_estop.json Script.Eval | Out-Null; Start-Sleep -Seconds 3
  Pa rpc --cube $cube --params-file ..\verify\script_release.json Script.Eval | Out-Null; Start-Sleep -Seconds 2
  Pa rpc --cube $cube Switch.Set id=0 on=true | Out-Null
} else { Say "-NoToggle: 전원 이벤트 시험 건너뜀 (online·status 만 본다)" }
Receive-Job -Job $job -Wait | Out-Null; Remove-Job $job
$w = Get-Content $watchOut -Encoding UTF8
$w | ForEach-Object { Add-Content -Path $logf -Value $_ -Encoding UTF8 }
$kinds = @{ "online" = $false; "status/switch:0" = $false; "events/rpc" = $false; "estop" = $false }
foreach ($l in $w) {
  if ($l -match '\s(online)\s') { $kinds["online"] = $true }
  if ($l -match 'status/switch:0') { $kinds["status/switch:0"] = $true }
  if ($l -match 'events/rpc') { $kinds["events/rpc"] = $true }
  if ($l -match '"event":\s*"estop"') { $kinds["estop"] = $true }
}
foreach ($k in $kinds.Keys) { Say ("  {0}: {1}" -f $k, $(if ($kinds[$k]) { "받음" } else { "못 받음" })) }
Say ("watch 원문: " + $watchOut)

# ── 8. 사람이 볼 것 ──
Step "8. 사람이 확인할 것"
Say "V1: 지금 helpai 앱에서 $cube 값이 계속 갱신되는지 (큐브와 플러그가 같은 계정으로 동시에 붙어 있는 상태)"
Say "V2: (가능하면) 담당자에게 mosquitto 로그의 Denied 줄 확인 요청"
Say ""
Say "끝. 결과 기록: $logf"
Set-Location $root
