# PyTorch (CUDA 12.8, RTX 50 series sm_120) into F:\helpai-train\.venv. Caches stay on F:.
$ErrorActionPreference = "Continue"
$base = "F:\helpai-train"
$env:PIP_CACHE_DIR = "$base\pip-cache"
$env:HF_HOME = "$base\hf-home"
$py = "$base\.venv\Scripts\python.exe"
& $py -m pip install -U pip wheel
& $py -m pip install torch --index-url https://download.pytorch.org/whl/cu128
& $py -c "import torch; print('TORCH', torch.__version__, 'cuda', torch.version.cuda, 'avail', torch.cuda.is_available()); print('CAP', torch.cuda.get_device_capability(0) if torch.cuda.is_available() else None); print('ARCH', torch.cuda.get_arch_list() if torch.cuda.is_available() else None)"
