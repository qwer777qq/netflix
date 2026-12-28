param([Parameter(Mandatory=$true)][string]$Destination)
$ErrorActionPreference = 'Stop'
$engineDir = [IO.Path]::GetFullPath($Destination)
foreach ($command in @('git','uv','ffmpeg','ffprobe')) {
    if (-not (Get-Command $command -ErrorAction SilentlyContinue)) { throw "Missing command: $command" }
}
$revision = 'ede53c597821f74383b1e5d4d217b1a18d36197d'
if (-not (Test-Path -LiteralPath $engineDir)) {
    & git clone https://github.com/OpenTalker/SadTalker.git $engineDir
    if ($LASTEXITCODE -ne 0) { throw 'Clone failed' }
    & git -C $engineDir checkout --detach $revision
    if ($LASTEXITCODE -ne 0) { throw 'Revision unavailable' }
}
$actual = & git -C $engineDir rev-parse HEAD
if ($actual -ne $revision) { throw 'Existing checkout differs; use a separate empty destination. No checkout was changed.' }
Push-Location -LiteralPath $engineDir
try {
    if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
        & uv venv --python 3.10 .venv
        if ($LASTEXITCODE -ne 0) { throw 'Environment creation failed' }
    }
    & uv pip install --python .venv/Scripts/python.exe torch==2.5.1 torchvision==0.20.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cu121
    if ($LASTEXITCODE -ne 0) { throw 'Torch install failed' }
    Get-Content requirements.txt | Where-Object { $_ -notmatch '^gradio|^face_alignment' } | Set-Content -Encoding utf8 requirements-local.txt
    & uv pip install --python .venv/Scripts/python.exe -r requirements-local.txt numpy==1.23.4 numba==0.60.0 'opencv-python<4.12' 'setuptools<81'
    if ($LASTEXITCODE -ne 0) { throw 'Dependency install failed' }
    $models = Get-Content -LiteralPath "$PSScriptRoot/local-models.json" -Raw | ConvertFrom-Json
    foreach ($model in $models) {
        $target = Join-Path $engineDir $model.file
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
        if (-not (Test-Path -LiteralPath $target)) {
            Invoke-WebRequest -Uri $model.url -OutFile "$target.part"
            $hash = (Get-FileHash -LiteralPath "$target.part" -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($hash -ne $model.sha256) { throw "Model hash mismatch: $($model.file). Partial file kept for inspection." }
            Move-Item -LiteralPath "$target.part" -Destination $target
        }
        if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant() -ne $model.sha256) {
            throw "Existing model hash mismatch: $($model.file)"
        }
    }
    & .venv/Scripts/python.exe -c "import torch, safetensors, cv2, gfpgan, librosa; print('CUDA available:', torch.cuda.is_available())"
    if ($LASTEXITCODE -ne 0) { throw 'Runtime import check failed' }
} finally { Pop-Location }
Write-Output 'Local runtime installed. Generation and visual/audio review are separate steps.'
