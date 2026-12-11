import os
import sys
import shutil
import winreg
from datetime import datetime
import tkinter as tk
from tkinter import filedialog, messagebox
import pythoncom
import win32com.client
import win32timezone  # noqa: F401 - requerido por pywintypes al leer campos DateTime de Access


TARGET_AUTO_ID = 54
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


def fmt_time(val):
    if val is None:
        return "N/A"
    try:
        return f"{int(val.hour):02d}:{int(val.minute):02d}"
    except Exception:
        return str(val)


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

        rs = win32com.client.Dispatch("ADODB.Recordset")
        rs.Open(
            f"SELECT s.AutoID, s.MenuGroupID, g.MenuGroupText, s.WeekDay, s.AvailStartTime, s.AvailStopTime "
            f"FROM MenuGroupSchedule s LEFT JOIN MenuGroups g ON s.MenuGroupID = g.MenuGroupID "
            f"WHERE s.AutoID = {TARGET_AUTO_ID}",
            conn,
        )

        if rs.EOF:
            rs.Close()
            conn.Close()
            messagebox.showinfo(
                "Sin cambios",
                f"El registro AutoID = {TARGET_AUTO_ID} no existe en MenuGroupSchedule (posiblemente ya fue eliminado).\n\nBase: {db_path}",
            )
            return

        mg_id = rs.Fields("MenuGroupID").Value
        mg_name = str(rs.Fields("MenuGroupText").Value or "").strip()
        wd = int(rs.Fields("WeekDay").Value or 0)
        wd_name = DAY_NAMES.get(wd, str(wd))
        t_start = fmt_time(rs.Fields("AvailStartTime").Value)
        t_stop = fmt_time(rs.Fields("AvailStopTime").Value)
        rs.Close()
        conn.Close()
        conn = None

        confirm = messagebox.askyesno(
            "Confirmar eliminación",
            f"Se encontró el siguiente registro en MenuGroupSchedule:\n\n"
            f"Base: {db_path}\n"
            f"AutoID: {TARGET_AUTO_ID}\n"
            f"Grupo: {mg_name} (MenuGroupID = {mg_id})\n"
            f"Día: {wd_name} (WeekDay = {wd})\n"
            f"Horario: {t_start} - {t_stop}\n\n"
            f"Se creará un respaldo automático antes de eliminarlo.\n"
            f"¿Desea eliminar este registro ahora?",
        )
        if not confirm:
            return

        # Crear respaldo automático junto a la base
        base_no_ext, ext = os.path.splitext(db_path)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = f"{base_no_ext}_backup_{stamp}{ext}"
        shutil.copy2(db_path, backup_path)

        # Eliminar el registro AutoID = 54
        conn = open_connection(db_path)
        conn.Execute(f"DELETE FROM MenuGroupSchedule WHERE AutoID = {TARGET_AUTO_ID}")

        # Verificar eliminación
        rs_chk = win32com.client.Dispatch("ADODB.Recordset")
        rs_chk.Open(f"SELECT COUNT(*) AS Cnt FROM MenuGroupSchedule WHERE AutoID = {TARGET_AUTO_ID}", conn)
        remaining = int(rs_chk.Fields("Cnt").Value or 0)
        rs_chk.Close()
        conn.Close()
        conn = None

        if remaining == 0:
            messagebox.showinfo(
                "Listo",
                f"Se eliminó correctamente el registro AutoID = {TARGET_AUTO_ID} ({mg_name} - {wd_name} {t_start}-{t_stop}).\n\n"
                f"Respaldo guardado en:\n{backup_path}",
            )
        else:
            messagebox.showwarning(
                "Aviso",
                f"No se pudo verificar la eliminación de AutoID = {TARGET_AUTO_ID}. Asegúrese de que Aldelo esté cerrado e intente nuevamente.",
            )

    except Exception as e:
        if conn is not None:
            try:
                conn.Close()
            except Exception:
                pass
        messagebox.showerror("Error", f"Ocurrió un error al procesar la base de datos:\n\n{e}")


if __name__ == "__main__":
    main()
