import os
import sys
import ctypes
import shutil
import socket
import json
import time
import subprocess
import urllib.request

def is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False

def elevate():
    """Relaunches the current script or executable with Administrator privileges (UAC prompt)."""
    if getattr(sys, "frozen", False):
        exe = sys.executable
        args = " ".join([f'"{a}"' for a in sys.argv[1:]])
    else:
        exe = sys.executable
        args = f'"{os.path.abspath(__file__)}" ' + " ".join([f'"{a}"' for a in sys.argv[1:]])
    
    ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, args, None, 1)
    sys.exit(0)

def get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def run_cmd(cmd: str, desc: str = "") -> bool:
    try:
        res = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=30)
        return res.returncode == 0
    except Exception as e:
        print(f" [!] Error en {desc}: {e}")
        return False

def run_ps(script: str, desc: str = "") -> bool:
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, timeout=30
        )
        if res.returncode != 0 and res.stderr:
            print(f" [!] Detalle en {desc}: {res.stderr.strip()}")
        return res.returncode == 0
    except Exception as e:
        print(f" [!] Error en {desc}: {e}")
        return False

def detect_active_aldelo_db():
    """Detecta la base de datos activa de Aldelo escaneando todos los usuarios, versiones, vistas 32/64-bit y carpetas de Aldelo."""
    import winreg

    def _is_demo(p: str) -> bool:
        low = (p or "").strip().lower().replace("/", "\\")
        return (not low) or os.path.basename(low) == "adresdemo.mdb" or "\\samples\\" in low

    def _has_ldb(p: str) -> bool:
        base, _ = os.path.splitext(p)
        return os.path.exists(base + ".ldb") or os.path.exists(base + ".LDB")

    def _extract(raw):
        if raw is None:
            return None
        s = str(raw).strip().strip('"').strip("'")
        if "data source=" in s.lower():
            for part in s.split(";"):
                if part.strip().lower().startswith("data source="):
                    s = part.split("=", 1)[1].strip().strip('"').strip("'")
                    break
        return s or None

    def _enum_subkeys(root, base, flags):
        yield base
        try:
            with winreg.OpenKey(root, base, 0, flags) as k:
                i = 0
                while True:
                    try:
                        yield f"{base}\\{winreg.EnumKey(k, i)}"
                        i += 1
                    except OSError:
                        break
        except Exception:
            pass

    candidates = []
    base_roots = [
        r"Software\VB and VBA Program Settings\Aldelo For Restaurants",
        r"Software\VB and VBA Program Settings\Aldelo",
        r"Software\Aldelo\Aldelo For Restaurants",
    ]
    views = [
        winreg.KEY_READ | winreg.KEY_WOW64_32KEY,
        winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
    ]
    val_names = ("Data Source", "DatabasePath", "DBPath")

    def _scan_root(hive, prefix, flags):
        for base in base_roots:
            full = f"{prefix}\\{base}" if prefix else base
            for sub in _enum_subkeys(hive, full, flags):
                try:
                    with winreg.OpenKey(hive, sub, 0, flags) as k:
                        for vn in val_names:
                            try:
                                v, _ = winreg.QueryValueEx(k, vn)
                                if v:
                                    candidates.append(v)
                            except Exception:
                                pass
                except Exception:
                    pass

    try:
        for fl in views:
            _scan_root(winreg.HKEY_CURRENT_USER, "", fl)
            _scan_root(winreg.HKEY_LOCAL_MACHINE, "", fl)

        i = 0
        sids = []
        while True:
            try:
                sids.append(winreg.EnumKey(winreg.HKEY_USERS, i))
                i += 1
            except OSError:
                break
        for sid in sids:
            if sid in (".DEFAULT", "S-1-5-18", "S-1-5-19", "S-1-5-20"):
                continue
            if sid.endswith("_Classes"):
                for vs in (
                    f"{sid}\\VirtualStore\\MACHINE\\SOFTWARE\\WOW6432Node\\VB and VBA Program Settings\\Aldelo For Restaurants",
                    f"{sid}\\VirtualStore\\MACHINE\\SOFTWARE\\VB and VBA Program Settings\\Aldelo For Restaurants",
                ):
                    for sub in _enum_subkeys(winreg.HKEY_USERS, vs, winreg.KEY_READ):
                        try:
                            with winreg.OpenKey(winreg.HKEY_USERS, sub, 0, winreg.KEY_READ) as k:
                                for vn in val_names:
                                    try:
                                        v, _ = winreg.QueryValueEx(k, vn)
                                        if v:
                                            candidates.append(v)
                                    except Exception:
                                        pass
                        except Exception:
                            pass
            else:
                for fl in views:
                    _scan_root(winreg.HKEY_USERS, sid, fl)
    except Exception:
        pass

    # Fallback: carpetas estándar de bases de datos de Aldelo (excluyendo Samples/Demo)
    for folder in (
        r"C:\ProgramData\Aldelo\Aldelo For Restaurants\Databases",
        r"C:\Aldelo\Databases",
    ):
        if os.path.isdir(folder):
            for r, dirs, files in os.walk(folder):
                dirs[:] = [d for d in dirs if d.lower() != "samples"]
                for fn in files:
                    if fn.lower().endswith(".mdb") and fn.lower() != "adresdemo.mdb":
                        candidates.append(os.path.join(r, fn))

    ranked = []
    seen = set()
    for raw in candidates:
        p = _extract(raw)
        if not p:
            continue
        norm = os.path.normpath(p)
        low = norm.lower()
        if low in seen or not os.path.isfile(norm):
            continue
        seen.add(low)
        try:
            mtime = os.path.getmtime(norm)
        except Exception:
            mtime = 0.0
        ranked.append((not _is_demo(norm), _has_ldb(norm), mtime, norm))

    if not ranked:
        return None
    ranked.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    return ranked[0][3]


def main():
    # Force UTF-8 console output
    if sys.platform.startswith("win"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    # Ensure Administrator privileges
    if not is_admin():
        print(" [i] Solicitando permisos de Administrador...")
        elevate()

    print()
    print("=" * 70)
    print("     >>> INSTALADOR Y ACTIVADOR DEL SERVICIO ALDELO COMANDERO <<<")
    print("=" * 70)
    print(" Este instalador:")
    print("  1. Instalara los archivos en C:\\AldeloComandero")
    print("  2. Desbloqueara el puerto 8000 en el Firewall de Windows")
    print("  3. Configurara la red Wi-Fi en modo Privado para aceptar conexiones")
    print("  4. Configurara el servicio de Windows para iniciar AUTOMATICAMENTE")
    print("     cada vez que se reinicie o encienda la computadora.")
    print("=" * 70)
    print()

    target_dir = r"C:\AldeloComandero"
    os.makedirs(target_dir, exist_ok=True)

    # 1. Detener procesos existentes para permitir sobreescritura de archivos
    print(" [1/7] Deteniendo instancias previas si existen...")
    run_cmd('powershell -NoProfile -Command "Stop-ScheduledTask -TaskName \'AldeloComandero_Service\' -ErrorAction SilentlyContinue"')
    run_cmd('taskkill /F /IM AldeloComandero.exe /T')
    time.sleep(1)

    # 2. Localizar y copiar AldeloComandero.exe
    print(" [2/7] Instalando ejecutable AldeloComandero.exe...")
    source_exe = None
    candidate_paths = []
    
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            candidate_paths.append(os.path.join(meipass, "AldeloComandero.exe"))
        candidate_paths.append(os.path.join(os.path.dirname(sys.executable), "AldeloComandero.exe"))
        candidate_paths.append(os.path.join(os.path.dirname(sys.executable), "dist", "AldeloComandero.exe"))

    base_script = os.path.dirname(os.path.abspath(__file__))
    candidate_paths.extend([
        os.path.join(base_script, "AldeloComandero.exe"),
        os.path.join(base_script, "dist", "AldeloComandero.exe"),
        r"C:\Users\echoe\OneDrive\Documents\aldelo-comandero-main\aldelo-comandero-main\dist\AldeloComandero.exe",
        os.path.join(target_dir, "AldeloComandero.exe")
    ])

    for cp in candidate_paths:
        if os.path.exists(cp) and os.path.abspath(cp).lower() != os.path.join(target_dir, "AldeloComandero.exe").lower():
            source_exe = cp
            break

    target_exe = os.path.join(target_dir, "AldeloComandero.exe")
    if source_exe and os.path.exists(source_exe):
        shutil.copy2(source_exe, target_exe)
        print(f"       Copiado desde: {source_exe}")
    elif os.path.exists(target_exe):
        print(f"       Usando ejecutable existente en: {target_exe}")
    else:
        print(" [!] ERROR: No se encontro AldeloComandero.exe para instalar.")
        input(" Presione Enter para salir...")
        return

    # 3. Configurar config.json (detectando la base activa de Aldelo en el Registro)
    print(" [3/7] Configurando base de datos y ajustes en config.json...")
    target_config = os.path.join(target_dir, "config.json")
    detected_db = detect_active_aldelo_db()

    cfg = {
        "database_path": detected_db or "",
        "auto_registry": True,
        "port": 8000
    }

    # Preservar otros ajustes (ej. ui_buttons) si ya existe config.json
    source_config = os.path.join(base_script, "config.json")
    for cfg_src in (source_config, target_config):
        if os.path.exists(cfg_src):
            try:
                with open(cfg_src, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    cfg.update(loaded)
            except Exception:
                pass

    # Siempre priorizar la base activa detectada en esta PC
    if detected_db:
        cfg["database_path"] = detected_db
    elif cfg.get("database_path") and not os.path.exists(cfg.get("database_path")):
        cfg["database_path"] = ""

    with open(target_config, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    print(f"       Base de datos vinculada: {cfg.get('database_path') or '(Auto-deteccion en vivo)'}")

    # Copiar icono si existe
    source_ico = os.path.join(base_script, "app.ico")
    if os.path.exists(source_ico):
        shutil.copy2(source_ico, os.path.join(target_dir, "app.ico"))

    # 4. Configurar Firewall de Windows
    print(" [4/7] Configurando reglas de Firewall de Windows...")
    run_cmd('netsh advfirewall firewall delete rule name="Aldelo Comandero 8000"')
    run_cmd('netsh advfirewall firewall delete rule name="Aldelo Comandero EXE"')
    run_cmd('netsh advfirewall firewall add rule name="Aldelo Comandero 8000" dir=in action=allow protocol=TCP localport=8000 profile=any', "Firewall puerto 8000")
    run_cmd(f'netsh advfirewall firewall add rule name="Aldelo Comandero EXE" dir=in action=allow program="{target_exe}" profile=any', "Firewall EXE")
    print("       Puerto 8000 TCP habilitado para todos los perfiles de red.")

    # 5. Configurar Red como Privada y permisos de carpetas
    print(" [5/7] Configurando red Privada y permisos de carpetas...")
    run_ps('Get-NetConnectionProfile | Set-NetConnectionProfile -NetworkCategory Private -ErrorAction SilentlyContinue', "Red Privada")
    run_cmd(f'icacls "{target_dir}" /grant "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F" "Users:(OI)(CI)M" /T /C /Q', "Permisos C:\\AldeloComandero")
    db_path_cfg = cfg.get("database_path", "")
    if db_path_cfg and os.path.exists(os.path.dirname(db_path_cfg)):
        db_dir = os.path.dirname(db_path_cfg)
        run_cmd(f'icacls "{db_dir}" /grant "SYSTEM:(OI)(CI)F" /C /Q', "Permisos carpeta BD")
    print("       Red privada y permisos de sistema configurados correctamente.")

    # 6. Crear lanzador 100% silencioso (sin ventana negra) y registrar Servicio en Task Scheduler
    # IMPORTANTE: Se registra con el USUARIO REAL de Windows (LogonType Interactive, RunLevel Highest)
    # para que tenga acceso directo a HKCU de Aldelo (Base de datos + Estacion ID),
    # unidades de red mapeadas (Z:\), carpetas compartidas (\\SERVIDOR\...) e impresoras de red,
    # pero lanzado via wscript.exe + VBS (SW_HIDE = 0) para que JAMAS muestre ventana negra.
    print(" [6/7] Registrando Servicio oculto de inicio automatico con Windows...")
    vbs_launcher = os.path.join(target_dir, "iniciar_servicio_oculto.vbs")
    with open(vbs_launcher, "w", encoding="utf-8") as vf:
        vf.write(
            'Set WshShell = CreateObject("WScript.Shell")\n'
            f'WshShell.CurrentDirectory = "{target_dir}"\n'
            f'WshShell.Run """{target_exe}"" --service", 0, False\n'
        )

    ps_task_cmd = f"""
    $currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '//B "{vbs_launcher}"' -WorkingDirectory '{target_dir}'
    $triggerLogon = New-ScheduledTaskTrigger -AtLogOn -User $currentUser
    $principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName 'AldeloComandero_Service' -Action $action -Trigger $triggerLogon -Principal $principal -Settings $settings -Force | Out-Null
    """
    task_created = run_ps(ps_task_cmd, "Creacion de Tarea Programada")
    if task_created:
        print("       Servicio registrado: Se iniciara automaticamente con tu sesion de Windows (con acceso a red e impresoras).")
    else:
        print("       Advertencia: Verifique los permisos del Programador de Tareas.")

    # Crear accesos directos en el Escritorio
    print("       Creando acceso directo en el Escritorio...")
    ps_shortcut_cmd = f"""
    $WshShell = New-Object -comObject WScript.Shell
    $DesktopPath = [System.Environment]::GetFolderPath([System.Environment+SpecialFolder]::Desktop)
    $Shortcut = $WshShell.CreateShortcut("$DesktopPath\\Aldelo Comandero Servidor.lnk")
    $Shortcut.TargetPath = '{target_exe}'
    $Shortcut.WorkingDirectory = '{target_dir}'
    $Shortcut.Description = 'Aldelo Comandero Movil - Servidor Bridge'
    $Shortcut.Save()
    
    $CommonDesktop = [System.Environment]::GetFolderPath([System.Environment+SpecialFolder]::CommonDesktopDirectory)
    if ($CommonDesktop -and (Test-Path $CommonDesktop)) {{
        $ShortcutPublic = $WshShell.CreateShortcut("$CommonDesktop\\Aldelo Comandero Servidor.lnk")
        $ShortcutPublic.TargetPath = '{target_exe}'
        $ShortcutPublic.WorkingDirectory = '{target_dir}'
        $ShortcutPublic.Description = 'Aldelo Comandero Movil - Servidor Bridge'
        $ShortcutPublic.Save()
    }}
    """
    run_ps(ps_shortcut_cmd, "Crear acceso directo")

    # Crear script de desinstalacion en C:\AldeloComandero
    uninstaller_path = os.path.join(target_dir, "DESINSTALAR_SERVICIO.bat")
    with open(uninstaller_path, "w", encoding="utf-8") as f:
        f.write("""@echo off
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Solicitando permisos de Administrador...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process cmd -ArgumentList '/k \\"\\"%~f0\\"\\"' -Verb RunAs"
    exit /b
)
title Desinstalar Servicio Aldelo Comandero
echo ========================================================
echo   DESINSTALANDO SERVICIO ALDELO COMANDERO
echo ========================================================
echo Deteniendo y eliminando tarea programada...
powershell -NoProfile -Command "Stop-ScheduledTask -TaskName 'AldeloComandero_Service' -ErrorAction SilentlyContinue"
powershell -NoProfile -Command "Unregister-ScheduledTask -TaskName 'AldeloComandero_Service' -Confirm:$false -ErrorAction SilentlyContinue"
taskkill /F /IM AldeloComandero.exe /T >nul 2>&1

echo Eliminando reglas de Firewall...
netsh advfirewall firewall delete rule name="Aldelo Comandero 8000" >nul 2>&1
netsh advfirewall firewall delete rule name="Aldelo Comandero EXE" >nul 2>&1

echo.
echo ========================================================
echo   SERVICIO DESINSTALADO CORRECTAMENTE
echo ========================================================
pause
""")

    # 7. Iniciar el servicio y verificar estado
    print(" [7/7] Iniciando el servicio ahora...")
    run_cmd('powershell -NoProfile -Command "Start-ScheduledTask -TaskName \'AldeloComandero_Service\'"', "Iniciar servicio")
    
    # Esperar confirmacion de arranque
    local_ip = get_local_ip()
    is_live = False
    info_data = {}
    for attempt in range(8):
        time.sleep(1)
        try:
            req = urllib.request.Request("http://127.0.0.1:8000/api/info", headers={"User-Agent": "InstallerCheck"})
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                if resp.status == 200:
                    info_data = json.loads(resp.read().decode())
                    is_live = True
                    break
        except Exception:
            pass

    print()
    print("=" * 70)
    if is_live:
        print("          ¡INSTALACION Y ACTIVACION COMPLETADA CON EXITO!")
    else:
        print("          INSTALACION COMPLETADA (Iniciando servicio)")
    print("=" * 70)
    print(f"  [Estado]:          ACTIVO (Servicio de Windows en segundo plano)")
    print(f"  [Base de datos]:   {info_data.get('database_name', 'Detectando...')} ({info_data.get('database_path', cfg.get('database_path', ''))})")
    print(f"  [Estacion Aldelo]: Estacion {info_data.get('station_id', '?')}")
    print(f"  [Auto-reinicio]:   SI (Inicia con Windows automaticamente)")
    print(f"  [Firewall]:        Puerto 8000 TCP DESBLOQUEADO")
    print(f"  [Red]:             Modo PRIVADO habilitado")
    print(f"  [Ubicacion]:       {target_dir}")
    print(f"  [PC Local]:        http://localhost:8000")
    print(f"  [Enlace Tablets]:  http://{local_ip}:8000")
    print("-" * 70)
    print("  [*] INSTRUCCIONES PARA LAS TABLETS Y TELEFONOS:")
    print("     1. Asegurese de que la tablet este conectada al mismo Wi-Fi.")
    print("     2. Abra el navegador (Safari en iPad / Chrome en Android).")
    print(f"     3. Ingrese a la direccion:  http://{local_ip}:8000")
    print("     4. Agregue a 'Pantalla de Inicio' para usarlo a pantalla completa.")
    print("-" * 70)
    print("  [*] Si se reinicia o apaga este PC, el servicio se iniciara")
    print("      AUTOMATICAMENTE y las tablets podran seguir ingresando.")
    print("=" * 70)
    print()
    input(" Presione Enter para finalizar...")

if __name__ == "__main__":
    main()
