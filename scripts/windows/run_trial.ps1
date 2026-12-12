# trial: 1,280 rows x 1 epoch, logs GPU memory every second
$env:PYTHONUTF8 = 1
$env:HF_HOME = "F:\helpai-train\hf-home"
$py = "F:\helpai-train\.venv\Scripts\python.exe"
Set-Location F:\helpai-train\helpai-decision
$gpu = Start-Process -FilePath nvidia-smi -ArgumentList "--query-gpu=timestamp,memory.used,utilization.gpu", "--format=csv,noheader", "-l", "1" `
  -RedirectStandardOutput F:\helpai-train\logs\trial_gpu.csv -WindowStyle Hidden -PassThru
$t0 = Get-Date
& $py -m helpai_decide train --config F:\helpai-train\training_trial.yaml --data data/trial --base models/base --out runs/trial/model *> F:\helpai-train\logs\trial_train.log
$code = $LASTEXITCODE
$sec = [int]((Get-Date) - $t0).TotalSeconds
Stop-Process -Id $gpu.Id -Force -ErrorAction SilentlyContinue
$mem = Get-Content F:\helpai-train\logs\trial_gpu.csv | ForEach-Object { ($_ -split ',')[1].Trim() -replace ' MiB','' } | Where-Object { $_ -match '^\d+$' } | ForEach-Object { [int]$_ } | Measure-Object -Maximum
"TRIAL exit=$code seconds=$sec peak_gpu_MiB=$($mem.Maximum)"
