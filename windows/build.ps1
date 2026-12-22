$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\.."
if (Test-Path build/runtime) { throw "Use a clean build/runtime directory (remove previous staging first)" }
Expand-Archive build/python.zip build/runtime
$packages = "annotated_doc annotated_types anyio certifi click colorama distro dotenv fastapi h11 httpcore httpx idna imageio_ffmpeg jiter markdown_it mdurl multipart openai opentelemetry opentelemetry_api packaging pydantic pydantic_core pydantic_settings pygments python_multipart rich shellingham sniffio starlette tqdm typer typing_extensions.py typing_inspection uvicorn".Split(" ")
Get-ChildItem .venv/Lib/site-packages | Where-Object {
    $_.Name -in $packages -or ($_.Name -like "*.dist-info" -and (($_.Name -split "-")[0] -in ($packages + @("python_dotenv","markdown_it_py","typing_extensions"))))
} | Copy-Item -Destination build/runtime -Recurse -Exclude __pycache__,*.pyc
& build/compiler/ISCC.exe /Q windows/setup.iss
exit $LASTEXITCODE
