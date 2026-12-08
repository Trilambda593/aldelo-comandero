@echo off
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Solicitando permisos de Administrador para instalar la Impresora Virtual en Windows...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process cmd -ArgumentList '/k \"\"%~f0\"\"' -Verb RunAs"
    exit /b
)

title Instalar Impresora Virtual Aldelo (80mm) en Windows
echo ======================================================================
echo    INSTALADOR DE IMPRESORA VIRTUAL 'ALDELO VIRTUAL 80MM' EN WINDOWS
echo ======================================================================
echo.
echo Esto creara una impresora real en Windows (puerto RAW 127.0.0.1:9100)
echo para que puedas seleccionarla directamente dentro de ALDELO POS original
echo y ver la imagen exacta de cada comanda/precuenta en:
echo    http://localhost:8001/virtual-printer
echo.

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$portName = 'ALDELO_VIRTUAL_9100'; " ^
  "$printerName = 'ALDELO VIRTUAL 80MM'; " ^
  "if (-not (Get-PrinterPort -Name $portName -ErrorAction SilentlyContinue)) { " ^
  "  Add-PrinterPort -Name $portName -PrinterHostAddress '127.0.0.1' -PortNumber 9100; " ^
  "  Write-Host '[OK] Puerto TCP/IP 127.0.0.1:9100 creado.' -ForegroundColor Green; " ^
  "} else { Write-Host '[i] Puerto TCP/IP 127.0.0.1:9100 ya existe.' -ForegroundColor Cyan; } " ^
  "if (-not (Get-Printer -Name $printerName -ErrorAction SilentlyContinue)) { " ^
  "  Add-Printer -Name $printerName -DriverName 'Generic / Text Only' -PortName $portName; " ^
  "  Write-Host '[OK] Impresora ALDELO VIRTUAL 80MM instalada en Windows.' -ForegroundColor Green; " ^
  "} else { Write-Host '[i] La impresora ALDELO VIRTUAL 80MM ya estaba instalada.' -ForegroundColor Cyan; } "

echo.
echo ======================================================================
echo  LISTO! Ahora abre Aldelo POS original ^> Oficina ^> Ajustes de Estacion
echo  y selecciona la impresora:  ALDELO VIRTUAL 80MM
echo.
echo  Luego abre en tu navegador: http://localhost:8001/virtual-printer
echo ======================================================================
echo.
pause
