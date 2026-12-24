$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\.."
$runtime = Join-Path (Resolve-Path build) ("runtime-" + [guid]::NewGuid().ToString("N"))
Expand-Archive build/python.zip $runtime
$python = Join-Path $runtime "python.exe"
& uv pip install --python $python --target $runtime -r pyproject.toml
if ($LASTEXITCODE) { throw "Runtime dependency installation failed" }
& $python -c "import fastapi, openai, typer, uvicorn, multipart, pydantic_settings, imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"
if ($LASTEXITCODE) { throw "Runtime check failed" }
& build/compiler/ISCC.exe /Q "/DRuntimeDir=$runtime" windows/setup.iss
exit $LASTEXITCODE
