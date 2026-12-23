@echo off
setlocal
pushd "%~dp0"
uv run --no-project --python 3.13 --with mcpforunityserver==10.3.0 python agent.py %*
set rc=%errorlevel%
popd
exit /b %rc%
