@echo off
rem Claude Command Center launcher (Windows CMD).
rem Usage:  start.bat [project-path] [--port N] [--open]
rem With no path it watches the folder you run it from.
setlocal
set "CCC_DIR=%~dp0"
set "PROJ=%CD%"
set "FIRST=%~1"
if defined FIRST if not "%FIRST:~0,2%"=="--" (
  set "PROJ=%~f1"
  shift
)
set "PY=python"
where python >nul 2>nul || set "PY=py -3"
%PY% "%CCC_DIR%server.py" --project "%PROJ%" --app %1 %2 %3 %4
endlocal
