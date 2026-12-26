@echo off
rem Blender Web UI - Windows launcher.
rem Needs: Python 3 on PATH and Blender 5.x. If Blender is not installed in
rem "C:\Program Files\Blender Foundation", set BLENDER_BIN first, e.g.:
rem   set BLENDER_BIN=C:\path\to\blender.exe
setlocal
cd /d %~dp0..
set WEBUI_ROOT=%CD%
if not defined WEBUI_PORT set WEBUI_PORT=8082
echo Blender Web UI on http://127.0.0.1:%WEBUI_PORT%
python source\backend\server.py
