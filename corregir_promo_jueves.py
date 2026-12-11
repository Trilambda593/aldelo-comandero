import os
import sys
import uuid
import shutil
import winreg
from datetime import datetime
import tkinter as tk
from tkinter import filedialog, messagebox
import pythoncom
import win32com.client
import win32timezone  # noqa: F401 - requerido por pywintypes al leer campos DateTime de Access


DAY_NAMES = {
    1: "Lunes",
    2: "Martes",
    3: "Miércoles",
    4: "Jueves",
    5: "Viernes",
    6: "Sábado",
    7: "Domingo",
}


def get_aldelo_registry_db():
    subkeys = [
        r"Software\VB and VBA Program Settings\Aldelo For Restaurants\Version 3",
        r"Software\VB and VBA Program Settings\Aldelo For Restaurants\3",
        r"SOFTWARE\WOW6432Node\VB and VBA Program Settings\Aldelo For Restaurants\Version 3",
        r"SOFTWARE\WOW6432Node\VB and VBA Program Settings\Aldelo For Restaurants\3",
    ]
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for subkey in subkeys:
            try:
                key = winreg.OpenKey(root, subkey)
                val, _ = winreg.QueryValueEx(key, "Data Source")
                winreg.CloseKey(key)
                if val and os.path.isfile(str(val).strip()):
                    return str(val).strip()
            except Exception:
                pass
    return None


def find_initial_db():
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        return sys.argv[1]

    exe_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
    local_cand = os.path.join(exe_dir, "LA BONBONNIERE.mdb")
    if os.path.isfile(local_cand):
        return local_cand

    reg_db = get_aldelo_registry_db()
    if reg_db:
        return reg_db

    ceibos_cand = r"C:\Users\echoe\Music\ceibos\LA BONBONNIERE.mdb"
    if os.path.isfile(ceibos_cand):
        return ceibos_cand

    return None


def open_connection(db_path):
    pythoncom.CoInitialize()
    providers = [
        "Microsoft.Jet.OLEDB.4.0",
        "Microsoft.ACE.OLEDB.12.0",
        "Microsoft.ACE.OLEDB.16.0",
    ]
    last_err = None
    for prov in providers:
        try:
            conn = win32com.client.Dispatch("ADODB.Connection")
            conn.Open(f"Provider={prov};Data Source={db_path};Mode=Share Deny None;Persist Security Info=False;")
            return conn
        except Exception as e:
            last_err = e
    raise RuntimeError(f"No se pudo conectar a la base de datos:\n{last_err}")


def fmt_hm(val):
    if val is None:
        return None
    try:
        return f"{int(val.hour):02d}:{int(val.minute):02d}"
    except Exception:
        return None


def main():
    root = tk.Tk()
    root.withdraw()

    initial_db = find_initial_db()
    initial_dir = os.path.dirname(initial_db) if initial_db else os.path.expanduser("~")
    initial_file = os.path.basename(initial_db) if initial_db else ""

    db_path = filedialog.askopenfilename(
        title="Seleccione la base de datos Aldelo (.mdb)",
        initialdir=initial_dir,
        initialfile=initial_file,
        filetypes=[("Base de datos Access / Aldelo", "*.mdb;*.accdb"), ("Todos los archivos", "*.*")],
    )
    if not db_path:
        return

    conn = None
    try:
        conn = open_connection(db_path)

        # 1. Buscar el grupo PROMO JUEVES
        rs_g = win32com.client.Dispatch("ADODB.Recordset")
        rs_g.Open("SELECT MenuGroupID, MenuGroupText FROM MenuGroups", conn)
        target_gid = None
        target_name = None
        while not rs_g.EOF:
            name = str(rs_g.Fields("MenuGroupText").Value or "").strip()
            if name.upper() == "PROMO JUEVES":
                target_gid = int(rs_g.Fields("MenuGroupID").Value)
                target_name = name
                break
            rs_g.MoveNext()
        rs_g.Close()

        if target_gid is None:
            conn.Close()
            messagebox.showerror(
                "Grupo no encontrado",
                f"No se encontró el grupo 'PROMO JUEVES' en MenuGroups.\n\nBase: {db_path}",
            )
            return

        # 2. Leer horario actual de PROMO JUEVES (para conservar la hora del Jueves si ya existe)
        rs_s = win32com.client.Dispatch("ADODB.Recordset")
        rs_s.Open(
            f"SELECT AutoID, WeekDay, AvailStartTime, AvailStopTime FROM MenuGroupSchedule "
            f"WHERE MenuGroupID = {target_gid} ORDER BY WeekDay, AutoID",
            conn,
        )
        current_lines = []
        thu_start = "10:00"
        thu_stop = "23:00"
        while not rs_s.EOF:
            aid = int(rs_s.Fields("AutoID").Value)
            wd = int(rs_s.Fields("WeekDay").Value or 0)
            st = fmt_hm(rs_s.Fields("AvailStartTime").Value) or "00:00"
            sp = fmt_hm(rs_s.Fields("AvailStopTime").Value) or "00:01"
            current_lines.append(f"• {DAY_NAMES.get(wd, str(wd))}: {st} - {sp} (AutoID {aid})")
            if wd == 4 and not (st == "00:00" and sp in ("00:00", "00:01")):
                thu_start = st
                thu_stop = sp
            rs_s.MoveNext()
        rs_s.Close()
        conn.Close()
        conn = None

        before_txt = "\n".join(current_lines) if current_lines else "(Sin horarios configurados)"

        confirm = messagebox.askyesno(
            "Corregir horarios de PROMO JUEVES",
            f"Base: {db_path}\n"
            f"Grupo: {target_name} (MenuGroupID = {target_gid})\n\n"
            f"Estado ACTUAL:\n{before_txt}\n\n"
            f"Se corregirá a 7 días completos (sin duplicados):\n"
            f"• Lunes, Martes, Miércoles, Viernes, Sábado y Domingo: 00:00 - 00:01 (oculto)\n"
            f"• Jueves: {thu_start} - {thu_stop} (activo)\n\n"
            f"Se creará un respaldo automático antes de aplicar el cambio.\n"
            f"¿Desea continuar?",
        )
        if not confirm:
            return

        # 3. Respaldo automático
        base_no_ext, ext = os.path.splitext(db_path)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = f"{base_no_ext}_backup_{stamp}{ext}"
        shutil.copy2(db_path, backup_path)

        # 4. Reemplazar horarios de PROMO JUEVES dentro de una transacción
        conn = open_connection(db_path)
        conn.BeginTrans()
        try:
            conn.Execute(f"DELETE FROM MenuGroupSchedule WHERE MenuGroupID = {target_gid}")

            for wd in range(1, 8):
                if wd == 4:
                    st_sql = f"#{thu_start}:00#"
                    sp_sql = f"#{thu_stop}:00#"
                else:
                    st_sql = "#00:00:00#"
                    sp_sql = "#00:01:00#"
                guid_str = "{" + str(uuid.uuid4()).upper() + "}"
                conn.Execute(
                    f"INSERT INTO MenuGroupSchedule (MenuGroupID, WeekDay, AvailStartTime, AvailStopTime, RowOwner, RowGUID) "
                    f"VALUES ({target_gid}, {wd}, {st_sql}, {sp_sql}, 0, '{guid_str}')"
                )
            conn.CommitTrans()
        except Exception:
            try:
                conn.RollbackTrans()
            except Exception:
                pass
            raise

        # 5. Verificar resultado
        rs_v = win32com.client.Dispatch("ADODB.Recordset")
        rs_v.Open(
            f"SELECT WeekDay, AvailStartTime, AvailStopTime FROM MenuGroupSchedule "
            f"WHERE MenuGroupID = {target_gid} ORDER BY WeekDay",
            conn,
        )
        after_lines = []
        while not rs_v.EOF:
            wd = int(rs_v.Fields("WeekDay").Value or 0)
            st = fmt_hm(rs_v.Fields("AvailStartTime").Value) or "00:00"
            sp = fmt_hm(rs_v.Fields("AvailStopTime").Value) or "00:01"
            after_lines.append(f"• {DAY_NAMES.get(wd, str(wd))}: {st} - {sp}")
            rs_v.MoveNext()
        rs_v.Close()
        conn.Close()
        conn = None

        messagebox.showinfo(
            "Corrección completada",
            f"¡Listo! {target_name} quedó configurado correctamente:\n\n"
            + "\n".join(after_lines)
            + f"\n\nRespaldo guardado en:\n{backup_path}\n\n"
            + "Cierre y vuelva a abrir Aldelo POS para ver el cambio.",
        )

    except Exception as e:
        if conn is not None:
            try:
                conn.Close()
            except Exception:
                pass
        messagebox.showerror("Error", f"Ocurrió un error al corregir la base de datos:\n\n{e}")


if __name__ == "__main__":
    main()
