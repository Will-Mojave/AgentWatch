@echo off
rem Prefer the packaged EXE; fall back to running the Python source without a console
if exist "%~dp0AgentWatch.exe" (
  start "" "%~dp0AgentWatch.exe"
) else (
  start "" pyw "%~dp0agentwatch.py"
)
