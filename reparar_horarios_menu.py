import os
import sys
import shutil
import winreg
from datetime import datetime
from collections import Counter
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import pythoncom
import win32com.client
import win32timezone  # noqa: F401 - requerido por pywintypes al leer campos DateTime de Access


DAY_NAMES = {
    1: "1 - Lunes",
    2: "2 - Martes",
    3: "3 - Miércoles",
    4: "4 - Jueves",
    5: "5 - Viernes",
    6: "6 - Sábado",
    7: "7 - Domingo",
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


def is_hidden_slot(t_start, t_stop):
    return t_start == "00:00" and t_stop in ("00:00", "00:01")


class ScheduleApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Reparar Horarios de Menú - Aldelo (MenuGroupSchedule)")
        self.root.geometry("920x560")
        self.root.minsize(780, 440)

        self.db_path = None
        self.all_rows = []
        self.only_important_var = tk.BooleanVar(value=False)

        self._build_ui()

        initial_db = find_initial_db()
        self.select_db(initial_db)

    def _build_ui(self):
        top = ttk.Frame(self.root, padding=10)
        top.pack(fill=tk.X)

        ttk.Label(top, text="Base de datos:").pack(side=tk.LEFT)
        self.lbl_db = ttk.Label(top, text="(ninguna seleccionada)", font=("Segoe UI", 9, "bold"))
        self.lbl_db.pack(side=tk.LEFT, padx=(6, 12), fill=tk.X, expand=True)

        ttk.Button(top, text="Cambiar base (.mdb)", command=lambda: self.select_db(None)).pack(side=tk.RIGHT)
        ttk.Button(top, text="Recargar", command=self.load_schedules).pack(side=tk.RIGHT, padx=(0, 6))

        filt = ttk.Frame(self.root, padding=(10, 0, 10, 6))
        filt.pack(fill=tk.X)

        ttk.Checkbutton(
            filt,
            text="Mostrar solo horarios activos y duplicados (ocultar 00:00 - 00:01 normales)",
            variable=self.only_important_var,
            command=self.refresh_tree,
        ).pack(side=tk.LEFT)

        self.lbl_summary = ttk.Label(filt, text="", foreground="#b00020", font=("Segoe UI", 9, "bold"))
        self.lbl_summary.pack(side=tk.RIGHT)

        mid = ttk.Frame(self.root, padding=(10, 0, 10, 8))
        mid.pack(fill=tk.BOTH, expand=True)

        cols = ("autoid", "group", "day", "start", "stop", "inactive", "status")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="extended")
        self.tree.heading("autoid", text="AutoID")
        self.tree.heading("group", text="Grupo de Menú")
        self.tree.heading("day", text="Día")
        self.tree.heading("start", text="Inicio")
        self.tree.heading("stop", text="Fin")
        self.tree.heading("inactive", text="Grupo Inactivo")
        self.tree.heading("status", text="Estado")

        self.tree.column("autoid", width=70, anchor=tk.CENTER)
        self.tree.column("group", width=210, anchor=tk.W)
        self.tree.column("day", width=115, anchor=tk.W)
        self.tree.column("start", width=75, anchor=tk.CENTER)
        self.tree.column("stop", width=75, anchor=tk.CENTER)
        self.tree.column("inactive", width=95, anchor=tk.CENTER)
        self.tree.column("status", width=220, anchor=tk.W)

        self.tree.tag_configure("dup", background="#ffd6d6", foreground="#7a0000")
        self.tree.tag_configure("active", background="#e8f5e9", foreground="#1b5e20")
        self.tree.tag_configure("hidden", foreground="#666666")

        vsb = ttk.Scrollbar(mid, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        bottom = ttk.Frame(self.root, padding=10)
        bottom.pack(fill=tk.X)

        ttk.Label(
            bottom,
            text="Tip: Puedes seleccionar varias filas con Ctrl + clic. Siempre se crea respaldo automático antes de eliminar.",
            foreground="#444444",
        ).pack(side=tk.LEFT)

        ttk.Button(
            bottom,
            text="Eliminar seleccionadas (con respaldo)",
            command=self.delete_selected,
        ).pack(side=tk.RIGHT)

    def select_db(self, prefill_path):
        initial_dir = os.path.dirname(prefill_path) if prefill_path else os.path.expanduser("~")
        initial_file = os.path.basename(prefill_path) if prefill_path else ""
        chosen = filedialog.askopenfilename(
            title="Seleccione la base de datos Aldelo (.mdb)",
            initialdir=initial_dir,
            initialfile=initial_file,
            filetypes=[("Base de datos Access / Aldelo", "*.mdb;*.accdb"), ("Todos los archivos", "*.*")],
        )
        if not chosen:
            if not self.db_path:
                self.root.destroy()
            return
        self.db_path = chosen
        self.lbl_db.config(text=self.db_path)
        self.load_schedules()

    def load_schedules(self):
        if not self.db_path:
            return
        conn = None
        try:
            conn = open_connection(self.db_path)
            rs = win32com.client.Dispatch("ADODB.Recordset")
            rs.Open(
                "SELECT s.AutoID, s.MenuGroupID, g.MenuGroupText, g.MenuGroupInActive, "
                "s.WeekDay, s.AvailStartTime, s.AvailStopTime "
                "FROM MenuGroupSchedule s "
                "LEFT JOIN MenuGroups g ON s.MenuGroupID = g.MenuGroupID "
                "ORDER BY g.MenuGroupText, s.MenuGroupID, s.WeekDay, s.AutoID",
                conn,
            )
            rows = []
            while not rs.EOF:
                aid = int(rs.Fields("AutoID").Value)
                mg_id = int(rs.Fields("MenuGroupID").Value or 0)
                mg_name = str(rs.Fields("MenuGroupText").Value or f"(Grupo {mg_id})").strip()
                inactive = bool(rs.Fields("MenuGroupInActive").Value)
                wd = int(rs.Fields("WeekDay").Value or 0)
                t_start = fmt_time(rs.Fields("AvailStartTime").Value)
                t_stop = fmt_time(rs.Fields("AvailStopTime").Value)
                rows.append({
                    "autoid": aid,
                    "mg_id": mg_id,
                    "group": mg_name,
                    "inactive": inactive,
                    "wd": wd,
                    "day": DAY_NAMES.get(wd, str(wd)),
                    "start": t_start,
                    "stop": t_stop,
                    "is_hidden": is_hidden_slot(t_start, t_stop),
                })
                rs.MoveNext()
            rs.Close()
            conn.Close()
            conn = None

            counts = Counter((r["mg_id"], r["wd"]) for r in rows)
            for r in rows:
                r["is_dup"] = counts[(r["mg_id"], r["wd"])] > 1

            self.all_rows = rows
            self.refresh_tree()
        except Exception as e:
            if conn is not None:
                try:
                    conn.Close()
                except Exception:
                    pass
            messagebox.showerror("Error al leer horarios", f"No se pudo leer MenuGroupSchedule:\n\n{e}")

    def refresh_tree(self):
        for item in self.tree.get_children():
            self.tree.delete(item)

        only_imp = self.only_important_var.get()
        dup_count = sum(1 for r in self.all_rows if r["is_dup"])
        if dup_count:
            self.lbl_summary.config(text=f"⚠ Se detectaron {dup_count} filas con día duplicado (marcadas en rojo)")
        else:
            self.lbl_summary.config(text="Sin días duplicados en MenuGroupSchedule", foreground="#1b5e20")

        for r in self.all_rows:
            if only_imp and r["is_hidden"] and not r["is_dup"]:
                continue

            if r["is_dup"]:
                status = "⚠ DUPLICADO (activo)" if not r["is_hidden"] else "⚠ DUPLICADO (oculto)"
                tag = "dup"
            elif not r["is_hidden"]:
                status = "Horario activo"
                tag = "active"
            else:
                status = "Oculto (00:00 - 00:01)"
                tag = "hidden"

            self.tree.insert(
                "",
                tk.END,
                iid=str(r["autoid"]),
                values=(
                    r["autoid"],
                    r["group"],
                    r["day"],
                    r["start"],
                    r["stop"],
                    "Sí" if r["inactive"] else "No",
                    status,
                ),
                tags=(tag,),
            )

    def delete_selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Sin selección", "Seleccione al menos una fila de la lista para eliminar.")
            return

        sel_ids = [int(x) for x in sel]
        row_map = {r["autoid"]: r for r in self.all_rows}
        lines = []
        for aid in sel_ids:
            r = row_map.get(aid)
            if r:
                lines.append(f"• AutoID {aid}: {r['group']} | {r['day']} | {r['start']} - {r['stop']}")

        confirm = messagebox.askyesno(
            "Confirmar eliminación",
            f"Se eliminarán {len(sel_ids)} registro(s) de MenuGroupSchedule:\n\n"
            + "\n".join(lines[:15])
            + ("\n..." if len(lines) > 15 else "")
            + "\n\nSe creará un respaldo automático de la base antes de eliminar.\n¿Desea continuar?",
        )
        if not confirm:
            return

        conn = None
        try:
            base_no_ext, ext = os.path.splitext(self.db_path)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = f"{base_no_ext}_backup_{stamp}{ext}"
            shutil.copy2(self.db_path, backup_path)

            conn = open_connection(self.db_path)
            for aid in sel_ids:
                conn.Execute(f"DELETE FROM MenuGroupSchedule WHERE AutoID = {aid}")
            conn.Close()
            conn = None

            self.load_schedules()
            messagebox.showinfo(
                "Listo",
                f"Se eliminaron correctamente {len(sel_ids)} registro(s).\n\n"
                f"Respaldo guardado en:\n{backup_path}",
            )
        except Exception as e:
            if conn is not None:
                try:
                    conn.Close()
                except Exception:
                    pass
            messagebox.showerror("Error al eliminar", f"Ocurrió un error:\n\n{e}")


def main():
    root = tk.Tk()
    ScheduleApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
