import os
import sys
import shutil
import winreg
from datetime import datetime
import tkinter as tk
from tkinter import filedialog, messagebox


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


def main():
    root = tk.Tk()
    root.withdraw()

    initial_db = find_initial_db()
    initial_dir = os.path.dirname(initial_db) if initial_db else os.path.expanduser("~")
    initial_file = os.path.basename(initial_db) if initial_db else ""

    db_path = filedialog.askopenfilename(
        title="Seleccione la base de datos Aldelo (.mdb) a respaldar",
        initialdir=initial_dir,
        initialfile=initial_file,
        filetypes=[("Base de datos Access / Aldelo", "*.mdb;*.accdb"), ("Todos los archivos", "*.*")],
    )
    if not db_path:
        return

    base_no_ext, ext = os.path.splitext(db_path)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    default_backup_name = f"{os.path.basename(base_no_ext)}_respaldo_{stamp}{ext}"

    backup_path = filedialog.asksaveasfilename(
        title="Guardar respaldo como...",
        initialdir=os.path.dirname(db_path),
        initialfile=default_backup_name,
        defaultextension=ext,
        filetypes=[("Base de datos Access / Aldelo", "*.mdb;*.accdb"), ("Todos los archivos", "*.*")],
    )
    if not backup_path:
        return

    try:
        shutil.copy2(db_path, backup_path)
        size_mb = os.path.getsize(backup_path) / (1024 * 1024)
        messagebox.showinfo(
            "Respaldo completado",
            f"El respaldo se creó correctamente sin modificar la base original.\n\n"
            f"Original:\n{db_path}\n\n"
            f"Respaldo ({size_mb:.2f} MB):\n{backup_path}",
        )
    except Exception as e:
        messagebox.showerror("Error al respaldar", f"No se pudo crear el respaldo:\n\n{e}")


if __name__ == "__main__":
    main()
