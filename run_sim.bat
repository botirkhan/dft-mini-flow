@echo off
REM Full DFT regression on Vivado xsim: synth + scan + ATPG, RTL-vs-netlist equivalence,
REM pattern replay, every stuck-at fault injected, JTAG TAP, MBIST campaign, mutants.
REM Extra args go to scripts\run_regression.py (e.g. --fault-stride 10). Log: run_logs\run_sim.txt
setlocal enabledelayedexpansion
cd /d "%~dp0"
if not exist run_logs mkdir run_logs
set LOG=%~dp0run_logs\run_sim.txt
del /q run_logs\SIM_DONE.txt 2>nul
echo ==== run_sim %DATE% %TIME% ==== > "%LOG%"

where xvlog >nul 2>&1
if errorlevel 1 (
  set VSET=
  if exist "C:\AMDDesignTools\2026.1\Vivado\settings64.bat" set "VSET=C:\AMDDesignTools\2026.1\Vivado\settings64.bat"
  if not defined VSET (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0find_vivado.ps1" > run_logs\vset.txt 2>nul
    set /p VSET=<run_logs\vset.txt
  )
  if defined VSET (
    echo Using !VSET! >> "%LOG%"
    call "!VSET!" >> "%LOG%" 2>&1
  ) else (
    echo ERROR: Vivado settings64.bat not found >> "%LOG%"
  )
)
where xvlog xelab xsim >> "%LOG%" 2>&1

set PY=
where python >nul 2>&1 && set PY=python
if not defined PY ( where py >nul 2>&1 && set PY=py -3 )
echo PY=%PY% >> "%LOG%"
%PY% -m pip install --quiet yowasp-yosys python-sat >> "%LOG%" 2>&1

echo. >> "%LOG%"
echo ==== REGRESSION + MUTATION ==== >> "%LOG%"
%PY% scripts\run_regression.py --sim xsim %* >> "%LOG%" 2>&1
echo regression_rc=%ERRORLEVEL% >> "%LOG%"
echo done > run_logs\SIM_DONE.txt
echo ==== finished %TIME% ==== >> "%LOG%"
type "%LOG%"
endlocal
