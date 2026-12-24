param([string]$Compiler = "build/compiler/ISCC.exe")
$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\.."
$runtime = Join-Path (Resolve-Path build) ("runtime-" + [guid]::NewGuid().ToString("N"))
Expand-Archive build/python.zip $runtime
$python = Join-Path $runtime "python.exe"
& uv pip install --python $python --target $runtime -r pyproject.toml
if ($LASTEXITCODE) { throw "Runtime dependency installation failed" }
& $python -c "import fastapi, openai, typer, uvicorn, multipart, pydantic_settings, imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"
if ($LASTEXITCODE) { throw "Runtime check failed" }
& $Compiler /Q "/DRuntimeDir=$runtime" windows/setup.iss
if ($LASTEXITCODE) { throw "Installer build failed" }
$installer = Get-Item dist/ContentCreator-Setup-x64.exe
$hash = (Get-FileHash $installer.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath dist/SHA256SUMS.txt -Value "$hash  $($installer.Name)" -Encoding ascii
