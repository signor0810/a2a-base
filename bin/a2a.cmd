@echo off
rem Put a2a_base\bin on PATH so `a2a ...` works in cmd / PowerShell (and Cursor can allowlist Shell(a2a)).
python "%~dp0a2a.py" %*
