import os
import sys
import winreg
import pythoncom
import win32com.client
import json
import threading
import functools
from datetime import datetime
import uuid
from typing import List, Dict, Any, Optional

db_lock = threading.RLock()

def with_db_lock(func):
    """Garantiza acceso serializado thread-safe a Microsoft Access para soportar 5, 10 o más tablets concurrentes sin bloqueos ni colisiones OLEDB."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with db_lock:
            return func(*args, **kwargs)
    return wrapper

from backend.paths import get_config_path, get_static_dir, get_app_dir

CONFIG_PATH = get_config_path()
DEFAULT_MDB_PATH = r"C:\ProgramData\Aldelo\Aldelo For Restaurants\Databases\Samples\Standard\adResDemo.mdb"
IMG_BASE_URL = "/static/img"
STATIC_IMG_DIR = os.path.join(get_static_dir(), "img")
IMG_LOOKUP: Dict[str, str] = {}
if os.path.exists(STATIC_IMG_DIR):
    for root, dirs, files in os.walk(STATIC_IMG_DIR):
        for f in files:
            if f.lower().endswith(".png"):
                rel = os.path.relpath(os.path.join(root, f), STATIC_IMG_DIR).replace("\\", "/")
                key = os.path.splitext(f)[0].lower().strip()
                IMG_LOOKUP[key] = f"{IMG_BASE_URL}/{rel}"

def _is_demo_db_path(path: str) -> bool:
    p = (path or "").strip().lower().replace("/", "\\")
    if not p:
        return True
    name = os.path.basename(p)
    return name == "adresdemo.mdb" or "\\samples\\" in p


def _has_active_ldb(mdb_path: str) -> bool:
    try:
        base, _ = os.path.splitext(mdb_path)
        return os.path.exists(base + ".ldb") or os.path.exists(base + ".LDB")
    except Exception:
        return False


def _extract_mdb_path(raw_val: Any) -> Optional[str]:
    if raw_val is None:
        return None
    s = str(raw_val).strip().strip('"').strip("'")
    if not s:
        return None
    if "data source=" in s.lower():
        for part in s.split(";"):
            if part.strip().lower().startswith("data source="):
                s = part.split("=", 1)[1].strip().strip('"').strip("'")
                break
    return s if s else None


def _enum_registry_subkeys(root_hive, base_path: str, access_flags: int):
    """Yields base_path itself plus all immediate child subkeys under base_path."""
    yield base_path
    try:
        with winreg.OpenKey(root_hive, base_path, 0, access_flags) as parent:
            idx = 0
            while True:
                try:
                    child = winreg.EnumKey(parent, idx)
                    idx += 1
                    yield f"{base_path}\\{child}"
                except OSError:
                    break
    except Exception:
        pass


def _iter_aldelo_registry_values(value_name: str):
    """
    Yields values for `value_name` from Aldelo's Windows Registry across ALL versions and views:
      1. HKEY_CURRENT_USER (interactive user)
      2. HKEY_USERS\\<real user SID> (CRITICAL when running as Windows SYSTEM service!)
      3. HKEY_USERS\\<SID>_Classes\\VirtualStore\\MACHINE\\SOFTWARE\\... (UAC Virtualization)
      4. HKEY_LOCAL_MACHINE (both 32-bit WOW64_32KEY and 64-bit WOW64_64KEY views)
    Enumerates ALL subkeys under Aldelo For Restaurants / Aldelo (Version 3, 3.8, 4, etc.).
    """
    base_roots = [
        r"Software\VB and VBA Program Settings\Aldelo For Restaurants",
        r"Software\VB and VBA Program Settings\Aldelo",
        r"Software\Aldelo\Aldelo For Restaurants",
    ]
    seen = set()

    def _query_key(root_hive, key_path: str, flags: int):
        try:
            with winreg.OpenKey(root_hive, key_path, 0, flags) as k:
                val, _ = winreg.QueryValueEx(k, value_name)
                if val is not None and str(val).strip() != "":
                    return val
        except Exception:
            pass
        return None

    def _scan_hive_bases(root_hive, prefix: str, flags: int):
        for base in base_roots:
            full_base = f"{prefix}\\{base}" if prefix else base
            for sub in _enum_registry_subkeys(root_hive, full_base, flags):
                val = _query_key(root_hive, sub, flags)
                if val is not None:
                    key_id = (str(val).strip().lower(),)
                    if key_id not in seen:
                        seen.add(key_id)
                        yield val

    views = [
        winreg.KEY_READ | winreg.KEY_WOW64_32KEY,
        winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
    ]

    # 1. HKEY_CURRENT_USER
    for fl in views:
        yield from _scan_hive_bases(winreg.HKEY_CURRENT_USER, "", fl)

    # 2. HKEY_USERS (all real user SIDs + UAC VirtualStore hives)
    try:
        idx = 0
        sids = []
        while True:
            try:
                sids.append(winreg.EnumKey(winreg.HKEY_USERS, idx))
                idx += 1
            except OSError:
                break
        for sid in sids:
            if sid in (".DEFAULT", "S-1-5-18", "S-1-5-19", "S-1-5-20"):
                continue
            if sid.endswith("_Classes"):
                for vs_prefix in (
                    f"{sid}\\VirtualStore\\MACHINE\\SOFTWARE\\WOW6432Node\\VB and VBA Program Settings\\Aldelo For Restaurants",
                    f"{sid}\\VirtualStore\\MACHINE\\SOFTWARE\\VB and VBA Program Settings\\Aldelo For Restaurants",
                ):
                    for sub in _enum_registry_subkeys(winreg.HKEY_USERS, vs_prefix, winreg.KEY_READ):
                        val = _query_key(winreg.HKEY_USERS, sub, winreg.KEY_READ)
                        if val is not None:
                            key_id = (str(val).strip().lower(),)
                            if key_id not in seen:
                                seen.add(key_id)
                                yield val
            else:
                for fl in views:
                    yield from _scan_hive_bases(winreg.HKEY_USERS, sid, fl)
    except Exception:
        pass

    # 3. HKEY_LOCAL_MACHINE (32-bit and 64-bit registry views)
    for fl in views:
        yield from _scan_hive_bases(winreg.HKEY_LOCAL_MACHINE, "", fl)


def _rank_mdb_candidates(paths: List[str]) -> Optional[str]:
    """
    Ranks existing .mdb candidates:
      1. Non-demo DB with active .ldb lock file (currently open in Aldelo!)
      2. Non-demo DB with most recent modification timestamp
      3. Demo DB (only if no non-demo DB exists)
    """
    valid = []
    seen = set()
    for raw in paths:
        p = _extract_mdb_path(raw)
        if not p:
            continue
        norm = os.path.normpath(p)
        low = norm.lower()
        if low in seen:
            continue
        if os.path.isfile(norm):
            seen.add(low)
            is_demo = _is_demo_db_path(norm)
            has_ldb = _has_active_ldb(norm)
            try:
                mtime = os.path.getmtime(norm)
            except Exception:
                mtime = 0.0
            valid.append((not is_demo, has_ldb, mtime, norm))
    if not valid:
        return None
    valid.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    return valid[0][3]


def _scan_aldelo_databases_folder() -> Optional[str]:
    """Fallback scan of standard Aldelo Databases folders (excluding Samples / adResDemo.mdb)."""
    search_roots = [
        r"C:\ProgramData\Aldelo\Aldelo For Restaurants\Databases",
        r"C:\Aldelo\Databases",
    ]
    candidates = []
    for root_dir in search_roots:
        if not os.path.isdir(root_dir):
            continue
        for r, dirs, files in os.walk(root_dir):
            # Skip Samples folder
            dirs[:] = [d for d in dirs if d.lower() != "samples"]
            for fn in files:
                if fn.lower().endswith(".mdb") and fn.lower() != "adresdemo.mdb":
                    candidates.append(os.path.join(r, fn))
    return _rank_mdb_candidates(candidates)


def _scan_aldelo_registry_profiles() -> List[Dict[str, Any]]:
    """
    Escanea todas las claves de Aldelo en el Registro de Windows leyendo JUNTOS
    (database_path, station_id) de cada misma clave, evitando mezclar una BD nueva
    con un StationID viejo de otra instalación/usuario.
    """
    base_roots = [
        r"Software\VB and VBA Program Settings\Aldelo For Restaurants",
        r"Software\VB and VBA Program Settings\Aldelo",
        r"Software\Aldelo\Aldelo For Restaurants",
    ]
    views = [
        winreg.KEY_READ | winreg.KEY_WOW64_32KEY,
        winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
    ]
    profiles: List[Dict[str, Any]] = []
    seen_keys = set()

    def _read_profile_from_key(root_hive, key_path: str, flags: int, is_user_hive: bool):
        sig = (str(root_hive), key_path.lower(), flags)
        if sig in seen_keys:
            return
        seen_keys.add(sig)
        try:
            with winreg.OpenKey(root_hive, key_path, 0, flags) as k:
                mdb_path = None
                for vn in ("Data Source", "DatabasePath", "DBPath"):
                    try:
                        val, _ = winreg.QueryValueEx(k, vn)
                        cand = _extract_mdb_path(val)
                        if cand:
                            mdb_path = os.path.normpath(cand)
                            break
                    except Exception:
                        pass

                st_id = None
                for vn in ("Station ID", "StationID", "Station"):
                    try:
                        val, _ = winreg.QueryValueEx(k, vn)
                        if val is not None and str(val).strip() != "":
                            parsed = int(str(val).strip())
                            if parsed > 0:
                                st_id = parsed
                                break
                    except Exception:
                        pass

                if mdb_path or st_id:
                    exists = bool(mdb_path and os.path.isfile(mdb_path))
                    is_demo = _is_demo_db_path(mdb_path) if mdb_path else True
                    has_ldb = _has_active_ldb(mdb_path) if exists else False
                    try:
                        mtime = os.path.getmtime(mdb_path) if exists else 0.0
                    except Exception:
                        mtime = 0.0
                    profiles.append({
                        "mdb_path": mdb_path,
                        "exists": exists,
                        "is_demo": is_demo,
                        "has_ldb": has_ldb,
                        "is_user_hive": is_user_hive,
                        "mtime": mtime,
                        "station_id": st_id,
                        "key_path": key_path,
                    })
        except Exception:
            pass

    def _scan_hive(root_hive, prefix: str, flags: int, is_user_hive: bool):
        for base in base_roots:
            full_base = f"{prefix}\\{base}" if prefix else base
            for sub in _enum_registry_subkeys(root_hive, full_base, flags):
                _read_profile_from_key(root_hive, sub, flags, is_user_hive)

    # 1. HKEY_CURRENT_USER
    for fl in views:
        _scan_hive(winreg.HKEY_CURRENT_USER, "", fl, True)

    # 2. HKEY_USERS (real user SIDs + UAC VirtualStore)
    try:
        idx = 0
        sids = []
        while True:
            try:
                sids.append(winreg.EnumKey(winreg.HKEY_USERS, idx))
                idx += 1
            except OSError:
                break
        for sid in sids:
            if sid in (".DEFAULT", "S-1-5-18", "S-1-5-19", "S-1-5-20"):
                continue
            if sid.endswith("_Classes"):
                for vs_prefix in (
                    f"{sid}\\VirtualStore\\MACHINE\\SOFTWARE\\WOW6432Node\\VB and VBA Program Settings\\Aldelo For Restaurants",
                    f"{sid}\\VirtualStore\\MACHINE\\SOFTWARE\\VB and VBA Program Settings\\Aldelo For Restaurants",
                ):
                    for sub in _enum_registry_subkeys(winreg.HKEY_USERS, vs_prefix, winreg.KEY_READ):
                        _read_profile_from_key(winreg.HKEY_USERS, sub, winreg.KEY_READ, True)
            else:
                for fl in views:
                    _scan_hive(winreg.HKEY_USERS, sid, fl, True)
    except Exception:
        pass

    # 3. HKEY_LOCAL_MACHINE
    for fl in views:
        _scan_hive(winreg.HKEY_LOCAL_MACHINE, "", fl, False)

    profiles.sort(
        key=lambda p: (
            p["exists"],
            not p["is_demo"],
            p["has_ldb"],
            p["is_user_hive"],
            p["station_id"] is not None,
            p["mtime"],
        ),
        reverse=True,
    )
    return profiles


def get_aldelo_registry_database_path() -> Optional[str]:
    """Reads active database paths from Aldelo Windows Registry and picks the best non-demo active DB."""
    profiles = _scan_aldelo_registry_profiles()
    for p in profiles:
        if p["exists"] and not p["is_demo"]:
            return p["mdb_path"]
    for p in profiles:
        if p["exists"]:
            return p["mdb_path"]
    candidates = []
    for val_name in ("Data Source", "DatabasePath", "DBPath"):
        for val in _iter_aldelo_registry_values(val_name):
            candidates.append(val)
    return _rank_mdb_candidates(candidates)


def get_all_detected_databases() -> List[Dict[str, Any]]:
    """
    Returns all discovered .mdb databases on this PC (Registry + standard Aldelo folders + config.json)
    with metadata (source, is_demo, has_ldb, exists) so Oficina -> Otros can display and let the user pick one.
    """
    found: Dict[str, Dict[str, Any]] = {}

    def _add(raw_path: Any, source: str):
        p = _extract_mdb_path(raw_path)
        if not p:
            return
        norm = os.path.normpath(p)
        low = norm.lower()
        exists = os.path.isfile(norm)
        if not exists:
            return
        if low in found:
            if source not in found[low]["sources"]:
                found[low]["sources"].append(source)
            return
        try:
            mtime = os.path.getmtime(norm)
        except Exception:
            mtime = 0.0
        found[low] = {
            "path": norm,
            "name": os.path.basename(norm),
            "sources": [source],
            "is_demo": _is_demo_db_path(norm),
            "has_ldb": _has_active_ldb(norm),
            "mtime": mtime,
        }

    for val_name in ("Data Source", "DatabasePath", "DBPath"):
        for val in _iter_aldelo_registry_values(val_name):
            _add(val, "Registro Aldelo")

    for root_dir in (
        r"C:\ProgramData\Aldelo\Aldelo For Restaurants\Databases",
        r"C:\Aldelo\Databases",
    ):
        if os.path.isdir(root_dir):
            for r, dirs, files in os.walk(root_dir):
                for fn in files:
                    if fn.lower().endswith(".mdb"):
                        _add(os.path.join(r, fn), "Carpeta Aldelo")

    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                if cfg.get("database_path"):
                    _add(cfg.get("database_path"), "config.json")
        except Exception:
            pass

    items = list(found.values())
    items.sort(key=lambda x: (not x["is_demo"], "Registro Aldelo" in x["sources"], x["has_ldb"], x["mtime"]), reverse=True)
    return items


def get_database_path() -> str:
    # 0. Check explicit manual override in config.json (only if manual_database_path is True)
    cfg_path_val = None
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                custom = _extract_mdb_path(cfg.get("database_path"))
                if custom and os.path.isfile(custom):
                    cfg_path_val = custom
                    if cfg.get("manual_database_path") is True:
                        return custom
        except Exception:
            pass

    # 1. ALWAYS PRIORITIZE the active non-demo database configured in Aldelo's Windows Registry!
    reg_path = get_aldelo_registry_database_path()
    if reg_path and not _is_demo_db_path(reg_path):
        return reg_path

    # 2. Check config.json non-demo override
    if cfg_path_val and not _is_demo_db_path(cfg_path_val):
        return cfg_path_val

    # 3. Check environment variable
    env_path = _extract_mdb_path(os.environ.get("ALDELO_DB_PATH"))
    if env_path and os.path.isfile(env_path) and not _is_demo_db_path(env_path):
        return env_path

    # 4. Scan standard Aldelo Databases folders (excluding Samples / Demo)
    folder_db = _scan_aldelo_databases_folder()
    if folder_db:
        return folder_db

    # 5. If registry or config only had the Demo DB, use it
    if reg_path:
        return reg_path
    if cfg_path_val:
        return cfg_path_val

    # 6. Fallback default
    return DEFAULT_MDB_PATH

def get_aldelo_registry_station_id() -> Optional[int]:
    """
    Reads the active Station ID paired with the winning active Aldelo database in Registry
    (prioritizing active .ldb, HKCU/user hive, and matching the active DB path).
    """
    profiles = _scan_aldelo_registry_profiles()
    # 1. Estación de la misma clave de registro que la BD activa (con .ldb o más reciente no-demo)
    for p in profiles:
        if p["exists"] and not p["is_demo"] and p["station_id"] is not None:
            return p["station_id"]
    # 2. Cualquier perfil de usuario (HKCU / HKEY_USERS) con StationID válido
    for p in profiles:
        if p["is_user_hive"] and p["station_id"] is not None:
            return p["station_id"]
    # 3. Fallback general
    for p in profiles:
        if p["station_id"] is not None:
            return p["station_id"]
    for val_name in ("Station ID", "StationID", "Station"):
        for val in _iter_aldelo_registry_values(val_name):
            try:
                st = int(str(val).strip())
                if st > 0:
                    return st
            except Exception:
                pass
    return None

def get_station_id() -> int:
    # 0. Si el usuario fijó manualmente una estación en config.json, respetarla siempre
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                if cfg.get("manual_station_id") is True and cfg.get("station_id"):
                    return int(cfg["station_id"])
        except Exception:
            pass

    reg_st = get_aldelo_registry_station_id()
    if reg_st is not None and reg_st > 0:
        return reg_st

    valid_stations = get_all_station_ids()
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                if cfg.get("station_id"):
                    cfg_st = int(cfg["station_id"])
                    if not valid_stations or cfg_st in valid_stations:
                        return cfg_st
        except Exception:
            pass

    return valid_stations[0] if valid_stations else 1

@with_db_lock
def combine_orders(target_order_id: int, source_order_ids: List[int]) -> Dict[str, Any]:
    """
    Combines one or more open orders into `target_order_id` (keeping target's table).
    Moves all OrderTransactions to target_order_id, closes/voids merged source orders,
    and recalculates target order totals.
    """
    clean_sources = [int(sid) for sid in source_order_ids if sid and int(sid) != int(target_order_id)]
    if not clean_sources:
        return {"success": True, "target_order_id": int(target_order_id), "merged_count": 0}

    conn = get_connection()
    tax_rate = get_tax_rate()

    rs_t = win32com.client.Dispatch("ADODB.Recordset")
    rs_t.Open(f"SELECT OrderID, SalesTaxRate, GuestNumber FROM OrderHeaders WHERE OrderID = {int(target_order_id)}", conn)
    if rs_t.EOF:
        rs_t.Close()
        conn.Close()
        raise ValueError(f"Orden destino #{target_order_id} no encontrada")
    target_tax_rate = float(rs_t.Fields("SalesTaxRate").Value or tax_rate)
    target_guests = int(rs_t.Fields("GuestNumber").Value or 1)
    rs_t.Close()

    conn.BeginTrans()
    try:
        added_guests = 0
        for sid in clean_sources:
            # Read source guest count
            rs_sg = win32com.client.Dispatch("ADODB.Recordset")
            rs_sg.Open(f"SELECT GuestNumber FROM OrderHeaders WHERE OrderID = {sid}", conn)
            if not rs_sg.EOF:
                added_guests += int(rs_sg.Fields("GuestNumber").Value or 0)
            rs_sg.Close()

            # Move all transactions from source order to target order
            conn.Execute(f"UPDATE OrderTransactions SET OrderID = {int(target_order_id)} WHERE OrderID = {sid}")

            # Close/void source order so its old table is freed
            rs_s = win32com.client.Dispatch("ADODB.Recordset")
            rs_s.Open(
                f"SELECT OrderID, OrderStatus, SubTotal, SalesTaxAmountUsed, AmountDue, DineInTableID "
                f"FROM OrderHeaders WHERE OrderID = {sid}",
                conn, 1, 3
            )
            if not rs_s.EOF:
                rs_s.Fields("OrderStatus").Value = "3"
                rs_s.Fields("SubTotal").Value = 0.0
                rs_s.Fields("SalesTaxAmountUsed").Value = 0.0
                rs_s.Fields("AmountDue").Value = 0.0
                rs_s.Update()
            rs_s.Close()

        # Recalculate target order totals from all active transactions
        rs_sum = win32com.client.Dispatch("ADODB.Recordset")
        rs_sum.Open(
            f"SELECT ExtendedPrice, DiscountAmountUsed FROM OrderTransactions "
            f"WHERE OrderID = {int(target_order_id)} AND (TransactionStatus IS NULL OR TransactionStatus <> '3')",
            conn
        )
        sub = 0.0
        while not rs_sum.EOF:
            ep = float(rs_sum.Fields("ExtendedPrice").Value or 0.0)
            du = float(rs_sum.Fields("DiscountAmountUsed").Value or 0.0)
            sub += max(0.0, ep - du)
            rs_sum.MoveNext()
        rs_sum.Close()

        sub = round(sub, 2)
        tx = round(sub * (target_tax_rate / 100.0), 2)
        tot = round(sub + tx, 2)

        rs_u = win32com.client.Dispatch("ADODB.Recordset")
        rs_u.Open(
            f"SELECT OrderID, SubTotal, SalesTaxAmountUsed, AmountDue, GuestNumber "
            f"FROM OrderHeaders WHERE OrderID = {int(target_order_id)}",
            conn, 1, 3
        )
        if not rs_u.EOF:
            rs_u.Fields("SubTotal").Value = sub
            rs_u.Fields("SalesTaxAmountUsed").Value = tx
            rs_u.Fields("AmountDue").Value = tot
            if added_guests > 0:
                rs_u.Fields("GuestNumber").Value = target_guests + added_guests
            rs_u.Update()
        rs_u.Close()

        conn.CommitTrans()
        conn.Close()
        return {
            "success": True,
            "target_order_id": int(target_order_id),
            "merged_order_ids": clean_sources,
            "merged_count": len(clean_sources),
            "subtotal": sub,
            "tax_amount": tx,
            "total_due": tot
        }
    except Exception as e:
        try:
            conn.RollbackTrans()
        except Exception:
            pass
        conn.Close()
        raise e

@with_db_lock
def transfer_order_table(order_id: int, table_id: int = 0, order_type: str = "1") -> Dict[str, Any]:
    """Transfers an existing Aldelo order to another table or order type (1=Mesas, 2=Para Llevar, 3=Pedidos)."""
    conn = get_connection()
    rs = win32com.client.Dispatch("ADODB.Recordset")
    rs.Open(
        f"SELECT OrderID, OrderType, DineInTableID FROM OrderHeaders WHERE OrderID = {int(order_id)}",
        conn, 1, 3
    )
    if rs.EOF:
        rs.Close()
        conn.Close()
        raise ValueError(f"Orden #{order_id} no encontrada")

    clean_type = str(order_type or "1").strip()
    rs.Fields("OrderType").Value = clean_type
    if clean_type == "1" and table_id and int(table_id) > 0:
        rs.Fields("DineInTableID").Value = int(table_id)
    else:
        rs.Fields("DineInTableID").Value = None
    rs.Update()
    rs.Close()

    table_text = ""
    if clean_type == "1" and table_id and int(table_id) > 0:
        try:
            rs_t = win32com.client.Dispatch("ADODB.Recordset")
            rs_t.Open(f"SELECT DineInTableText FROM DineInTables WHERE DineInTableID = {int(table_id)}", conn)
            if not rs_t.EOF:
                table_text = str(rs_t.Fields("DineInTableText").Value or "").strip()
            rs_t.Close()
        except Exception:
            pass

    conn.Close()
    return {
        "success": True,
        "order_id": int(order_id),
        "order_type": clean_type,
        "table_id": int(table_id) if (clean_type == "1" and table_id) else 0,
        "table_text": table_text
    }

@with_db_lock
def split_order(order_id: int, splits: List[List[int]]) -> Dict[str, Any]:
    """
    Splits an existing Aldelo order into multiple open checks on the same table.
    `splits` is a list of new checks, each being a list of OrderTransactionIDs to move.
    """
    conn = get_connection()
    tax_rate = get_tax_rate()

    # Load original order metadata
    rs_orig = win32com.client.Dispatch("ADODB.Recordset")
    rs_orig.Open(f"SELECT * FROM OrderHeaders WHERE OrderID = {int(order_id)}", conn)
    if rs_orig.EOF:
        rs_orig.Close()
        conn.Close()
        raise ValueError(f"Orden #{order_id} no encontrada")

    orig_emp = int(rs_orig.Fields("EmployeeID").Value or 1)
    orig_station = int(rs_orig.Fields("StationID").Value or get_station_id())
    orig_type = str(rs_orig.Fields("OrderType").Value or "1")
    orig_table = int(rs_orig.Fields("DineInTableID").Value or 0)
    orig_tax_rate = float(rs_orig.Fields("SalesTaxRate").Value or tax_rate)
    rs_orig.Close()

    def _recalc_order(oid: int):
        rs_s = win32com.client.Dispatch("ADODB.Recordset")
        rs_s.Open(
            f"SELECT ExtendedPrice, DiscountAmountUsed FROM OrderTransactions "
            f"WHERE OrderID = {int(oid)} AND (TransactionStatus IS NULL OR TransactionStatus <> '3')",
            conn
        )
        sub = 0.0
        while not rs_s.EOF:
            ep = float(rs_s.Fields("ExtendedPrice").Value or 0.0)
            du = float(rs_s.Fields("DiscountAmountUsed").Value or 0.0)
            sub += max(0.0, ep - du)
            rs_s.MoveNext()
        rs_s.Close()
        sub = round(sub, 2)
        tx = round(sub * (orig_tax_rate / 100.0), 2)
        tot = round(sub + tx, 2)
        rs_u = win32com.client.Dispatch("ADODB.Recordset")
        rs_u.Open(f"SELECT OrderID, SubTotal, SalesTaxAmountUsed, AmountDue FROM OrderHeaders WHERE OrderID = {int(oid)}", conn, 1, 3)
        if not rs_u.EOF:
            rs_u.Fields("SubTotal").Value = sub
            rs_u.Fields("SalesTaxAmountUsed").Value = tx
            rs_u.Fields("AmountDue").Value = tot
            rs_u.Update()
        rs_u.Close()

    created_order_ids = []
    conn.BeginTrans()
    try:
        for tx_list in splits:
            clean_txs = [int(t) for t in tx_list if t]
            if not clean_txs:
                continue

            # Create new OrderHeaders row on same table
            rs_new = win32com.client.Dispatch("ADODB.Recordset")
            rs_new.Open("OrderHeaders", conn, 1, 3, 2)
            rs_new.AddNew()
            now = datetime.now()
            # Pasar fecha como string local evita que pywin32/COM la convierta a UTC (+5h en Ecuador)
            rs_new.Fields("OrderDateTime").Value = now.strftime("%Y-%m-%d %H:%M:%S")
            rs_new.Fields("EmployeeID").Value = orig_emp
            rs_new.Fields("StationID").Value = orig_station
            rs_new.Fields("OrderType").Value = orig_type
            rs_new.Fields("DineInTableID").Value = orig_table
            rs_new.Fields("GuestNumber").Value = 1
            rs_new.Fields("SalesTaxRate").Value = orig_tax_rate
            rs_new.Fields("OrderStatus").Value = "1"
            rs_new.Fields("SubTotal").Value = 0.0
            rs_new.Fields("SalesTaxAmountUsed").Value = 0.0
            rs_new.Fields("AmountDue").Value = 0.0
            rs_new.Fields("ParentOrderID").Value = int(order_id)
            rs_new.Fields("Kitchen1AlreadyPrinted").Value = True
            rs_new.Fields("Kitchen2AlreadyPrinted").Value = True
            rs_new.Fields("BarAlreadyPrinted").Value = True
            rs_new.Fields("RowGUID").Value = f"{{{str(uuid.uuid4()).upper()}}}"
            rs_new.Update()
            new_oid = int(rs_new.Fields("OrderID").Value)
            rs_new.Close()

            # Move transactions to the new order
            id_csv = ",".join(str(t) for t in clean_txs)
            conn.Execute(
                f"UPDATE OrderTransactions SET OrderID = {new_oid} "
                f"WHERE OrderID = {int(order_id)} AND OrderTransactionID IN ({id_csv})"
            )
            _recalc_order(new_oid)
            created_order_ids.append(new_oid)

        _recalc_order(order_id)
        conn.CommitTrans()
        conn.Close()
        return {
            "success": True,
            "original_order_id": int(order_id),
            "created_order_ids": created_order_ids
        }
    except Exception as e:
        try:
            conn.RollbackTrans()
        except Exception:
            pass
        conn.Close()
        raise e

@with_db_lock
def get_discounts() -> List[Dict[str, Any]]:
    """Returns active discounts from the Aldelo Discounts table."""
    conn = get_connection()
    rs = win32com.client.Dispatch("ADODB.Recordset")
    rs.Open(
        "SELECT DiscountID, DiscountText, DiscountAmount, DiscountBasis, "
        "DiscountedAmountTaxable, DiscountItemNotAvail, DiscountOrderNotAvail "
        "FROM Discounts "
        "WHERE DiscountInActive = False OR DiscountInActive IS NULL "
        "ORDER BY DiscountID ASC",
        conn
    )
    discounts = []
    while not rs.EOF:
        discounts.append({
            "id": int(rs.Fields("DiscountID").Value),
            "name": str(rs.Fields("DiscountText").Value or "").strip(),
            "amount": float(rs.Fields("DiscountAmount").Value or 0.0),
            "basis": str(rs.Fields("DiscountBasis").Value or "1").strip(),  # '1' = %, '2' = $
            "taxable": bool(rs.Fields("DiscountedAmountTaxable").Value),
            "item_not_avail": bool(rs.Fields("DiscountItemNotAvail").Value),
            "order_not_avail": bool(rs.Fields("DiscountOrderNotAvail").Value),
        })
        rs.MoveNext()
    rs.Close()
    conn.Close()
    return discounts

@with_db_lock
def apply_order_discount(
    order_id: int,
    mode: str,
    discount_id: Optional[int] = None,
    cash_amount: Optional[float] = None,
    tx_id: Optional[int] = None,
    employee_id: int = 1
) -> Dict[str, Any]:
    """Applies an order discount, item discount, or cash discount in Aldelo DB."""
    conn = get_connection()
    tax_rate = get_tax_rate()

    disc_info = None
    if discount_id is not None:
        rs_d = win32com.client.Dispatch("ADODB.Recordset")
        rs_d.Open(
            f"SELECT DiscountID, DiscountText, DiscountAmount, DiscountBasis, DiscountedAmountTaxable "
            f"FROM Discounts WHERE DiscountID = {int(discount_id)}",
            conn
        )
        if not rs_d.EOF:
            disc_info = {
                "id": int(rs_d.Fields("DiscountID").Value),
                "name": str(rs_d.Fields("DiscountText").Value or "").strip(),
                "amount": float(rs_d.Fields("DiscountAmount").Value or 0.0),
                "basis": str(rs_d.Fields("DiscountBasis").Value or "1").strip(),
                "taxable": bool(rs_d.Fields("DiscountedAmountTaxable").Value),
            }
        rs_d.Close()

    # 1. If item-level discount, update OrderTransactions row
    if mode == "item" and tx_id is not None and disc_info is not None:
        rs_tx = win32com.client.Dispatch("ADODB.Recordset")
        rs_tx.Open(f"SELECT * FROM OrderTransactions WHERE OrderTransactionID = {int(tx_id)}", conn, 1, 3)
        if not rs_tx.EOF:
            ext_price = float(rs_tx.Fields("ExtendedPrice").Value or 0.0)
            if disc_info["basis"] == "1":
                disc_used = round(ext_price * (disc_info["amount"] / 100.0), 2)
            else:
                disc_used = round(min(ext_price, disc_info["amount"]), 2)
            rs_tx.Fields("DiscountID").Value = disc_info["id"]
            rs_tx.Fields("DiscountAmount").Value = disc_info["amount"]
            rs_tx.Fields("DiscountBasis").Value = disc_info["basis"]
            rs_tx.Fields("DiscountTaxable").Value = disc_info["taxable"]
            rs_tx.Fields("DiscountAmountUsed").Value = disc_used
            rs_tx.Update()
        rs_tx.Close()

    # 2. Recompute subtotal from active OrderTransactions (after item discounts)
    rs_sum = win32com.client.Dispatch("ADODB.Recordset")
    rs_sum.Open(
        f"SELECT ExtendedPrice, DiscountAmountUsed FROM OrderTransactions "
        f"WHERE OrderID = {int(order_id)} AND (TransactionStatus IS NULL OR TransactionStatus <> '3')",
        conn
    )
    items_subtotal = 0.0
    while not rs_sum.EOF:
        ep = float(rs_sum.Fields("ExtendedPrice").Value or 0.0)
        du = float(rs_sum.Fields("DiscountAmountUsed").Value or 0.0)
        items_subtotal += max(0.0, ep - du)
        rs_sum.MoveNext()
    rs_sum.Close()
    items_subtotal = round(items_subtotal, 2)

    # 3. Update OrderHeaders
    rs_h = win32com.client.Dispatch("ADODB.Recordset")
    rs_h.Open(f"SELECT * FROM OrderHeaders WHERE OrderID = {int(order_id)}", conn, 1, 3)
    if rs_h.EOF:
        rs_h.Close()
        conn.Close()
        raise ValueError(f"Orden #{order_id} no encontrada")

    order_disc_used = float(rs_h.Fields("DiscountAmountUsed").Value or 0.0)
    cash_disc = float(rs_h.Fields("CashDiscountAmount").Value or 0.0)

    if mode == "order" and disc_info is not None:
        if disc_info["basis"] == "1":
            order_disc_used = round(items_subtotal * (disc_info["amount"] / 100.0), 2)
        else:
            order_disc_used = round(min(items_subtotal, disc_info["amount"]), 2)
        rs_h.Fields("DiscountID").Value = disc_info["id"]
        rs_h.Fields("DiscountAmount").Value = disc_info["amount"]
        rs_h.Fields("DiscountBasis").Value = disc_info["basis"]
        rs_h.Fields("DiscountTaxable").Value = disc_info["taxable"]
        rs_h.Fields("DiscountAmountUsed").Value = order_disc_used
    elif mode == "cash" and cash_amount is not None:
        cash_disc = round(max(0.0, min(items_subtotal, float(cash_amount))), 2)
        rs_h.Fields("CashDiscountAmount").Value = cash_disc
        rs_h.Fields("CashDiscountApprovalEmpID").Value = int(employee_id or 1)

    net_sub = round(max(0.0, items_subtotal - order_disc_used - cash_disc), 2)
    tax_amt = round(net_sub * (tax_rate / 100.0), 2)
    total_due = round(net_sub + tax_amt, 2)

    rs_h.Fields("SubTotal").Value = net_sub
    rs_h.Fields("SalesTaxAmountUsed").Value = tax_amt
    rs_h.Fields("AmountDue").Value = total_due
    rs_h.Update()
    rs_h.Close()
    conn.Close()

    return {
        "success": True,
        "order_id": int(order_id),
        "subtotal": net_sub,
        "tax_amount": tax_amt,
        "total_due": total_due,
        "discount_used": order_disc_used,
        "cash_discount": cash_disc
    }

@with_db_lock
def get_all_modifiers() -> List[Dict[str, Any]]:
    """Returns all active modifiers from MenuModifiers for the Modifier Selector screen."""
    conn = get_connection()
    rs = win32com.client.Dispatch("ADODB.Recordset")
    rs.Open(
        "SELECT MenuModifierID, MenuModifierText, AdditionalCost "
        "FROM MenuModifiers "
        "WHERE MenuModifierInActive = False OR MenuModifierInActive IS NULL "
        "ORDER BY MenuModifierText ASC",
        conn
    )
    mods = []
    while not rs.EOF:
        name = str(rs.Fields("MenuModifierText").Value or "").strip()
        if name:
            mods.append({
                "id": int(rs.Fields("MenuModifierID").Value),
                "name": name,
                "cost": float(rs.Fields("AdditionalCost").Value or 0.0)
            })
        rs.MoveNext()
    rs.Close()
    conn.Close()
    return mods

@with_db_lock
def get_track_guest_number() -> bool:
    """Reads GeneralSettings.TrackGuestNumber from Aldelo DB to know if Dine-In prompts for guest count."""
    try:
        conn = get_connection()
        rs = win32com.client.Dispatch("ADODB.Recordset")
        rs.Open("SELECT TOP 1 TrackGuestNumber FROM GeneralSettings", conn)
        val = True
        if not rs.EOF:
            raw = rs.Fields("TrackGuestNumber").Value
            if raw is not None:
                val = bool(raw)
        rs.Close()
        conn.Close()
        return val
    except Exception:
        return True

@with_db_lock
def get_all_station_ids() -> List[int]:
    """Returns list of all configured stations in StationSettings."""
    try:
        conn = get_connection()
        rs = win32com.client.Dispatch("ADODB.Recordset")
        rs.Open("SELECT StationID FROM StationSettings ORDER BY StationID ASC", conn)
        stations = []
        while not rs.EOF:
            sid = rs.Fields("StationID").Value
            if sid is not None:
                stations.append(int(sid))
            rs.MoveNext()
        rs.Close()
        conn.Close()
        return stations if stations else [1]
    except Exception:
        return [1]

def get_connection():
    pythoncom.CoInitialize()
    conn = win32com.client.Dispatch("ADODB.Connection")
    db_path = get_database_path()
    providers = [
        "Microsoft.ACE.OLEDB.12.0",
        "Microsoft.ACE.OLEDB.16.0",
        "Microsoft.Jet.OLEDB.4.0"
    ]
    last_err = None
    for prov in providers:
        try:
            conn.Open(f"Provider={prov};Data Source={db_path};Mode=Share Deny None;Persist Security Info=False;")
            return conn
        except Exception as e:
            last_err = e
            continue
    if last_err:
        raise last_err
    return conn

@with_db_lock
def get_security_setting(setting_name: str, default_level: int = 1) -> int:
    """Reads minimum security level from SecuritySettings table in Aldelo Access database."""
    try:
        conn = get_connection()
        rs = win32com.client.Dispatch("ADODB.Recordset")
        safe_name = setting_name.replace("'", "''")
        rs.Open(f"SELECT MinSecLevel, SecurityEnforced FROM SecuritySettings WHERE SecuritySettingText = '{safe_name}'", conn)
        if not rs.EOF:
            enforced = rs.Fields("SecurityEnforced").Value
            msl = rs.Fields("MinSecLevel").Value
            rs.Close()
            conn.Close()
            if enforced is False:
                return 0
            if msl is not None:
                try:
                    return int(str(msl).strip())
                except Exception:
                    return default_level
            return default_level
        rs.Close()
        conn.Close()
    except Exception as e:
        print(f"[get_security_setting] Note: {e}")
    return default_level

@with_db_lock
def get_employees():
    conn = get_connection()
    rs = win32com.client.Dispatch("ADODB.Recordset")
    rs.Open("SELECT EmployeeID, FirstName, LastName, AccessCode, SecurityLevel, IsAServer, DineInNotAvail FROM EmployeeFiles WHERE EmployeeInActive = False ORDER BY FirstName", conn)
    employees = []
    while not rs.EOF:
        raw_pin = rs.Fields("AccessCode").Value
        pin_str = str(raw_pin).strip() if raw_pin is not None else ""
        if not pin_str:
            rs.MoveNext()
            continue

        sec_raw = rs.Fields("SecurityLevel").Value
        try:
            sec_lvl = int(str(sec_raw).strip()) if sec_raw is not None else 1
        except Exception:
            sec_lvl = 1

        is_server = bool(rs.Fields("IsAServer").Value) if rs.Fields("IsAServer").Value is not None else True
        dine_in_not_avail = bool(rs.Fields("DineInNotAvail").Value) if rs.Fields("DineInNotAvail").Value is not None else False

        employees.append({
            "id": int(rs.Fields("EmployeeID").Value),
            "first_name": str(rs.Fields("FirstName").Value or "").strip(),
            "last_name": str(rs.Fields("LastName").Value or "").strip(),
            "pin": pin_str,
            "security_level": sec_lvl,
            "is_server": is_server,
            "dine_in_not_avail": dine_in_not_avail,
            "can_serve": not dine_in_not_avail
        })
        rs.MoveNext()
    rs.Close()
    conn.Close()
    return employees

@with_db_lock
def verify_pin(pin: str, action: Optional[str] = None) -> Dict[str, Any]:
    pin_clean = str(pin).strip()
    if not pin_clean:
        raise ValueError("Debe ingresar un PIN de acceso")

    employees = get_employees()
    target_emp = None
    for emp in employees:
        if emp["pin"] == pin_clean:
            target_emp = emp
            break

    # Master Admin fallback: si el usuario ingresa PIN "1" (acceso máximo)
    # y no hay un empleado con PIN "1", asociar al Administrador (ID 1 o primer nivel 5)
    if not target_emp and pin_clean == "1":
        target_emp = next((e for e in employees if e.get("id") == 1 and e.get("security_level") == 5), None)
        if not target_emp:
            target_emp = next((e for e in employees if e.get("security_level") == 5), None)

    if not target_emp:
        raise ValueError("Código de acceso incorrecto o mesero no registrado")

    sec_lvl = target_emp.get("security_level", 1)

    if action:
        act = action.lower().strip()
        if act in ["mesas", "dinein", "order", "mesero", "meseros"]:
            min_sec = get_security_setting("Enter New Order", 1)
            if sec_lvl < min_sec:
                raise PermissionError(f"Nivel de seguridad insuficiente ({sec_lvl} < {min_sec}) para acceder a Mesas")
            if target_emp.get("dine_in_not_avail", False):
                raise PermissionError("Acceso al Comedor desactivado para este empleado")

        elif act in ["revisar", "recall", "orders"]:
            min_sec = get_security_setting("Recall Order", 1)
            if sec_lvl < min_sec:
                raise PermissionError(f"Nivel de seguridad insuficiente ({sec_lvl} < {min_sec}) para Revisar Órdenes")

        elif act in ["backoffice", "oficina", "gerente", "manager"]:
            min_sec = get_security_setting("Back Office", 4)
            if sec_lvl < min_sec and sec_lvl < 4:
                raise PermissionError(f"Acceso denegado: Se requiere nivel de Gerente / Administrador ({min_sec})")

        elif act in ["void", "anular"]:
            min_sec = get_security_setting("Void Order", 3)
            if sec_lvl < min_sec:
                raise PermissionError(f"Se requiere nivel de Supervisor ({min_sec}) para anular")

    return target_emp

@with_db_lock
def get_table_groups():
    conn = get_connection()
    rs = win32com.client.Dispatch("ADODB.Recordset")
    rs.Open("SELECT TableGroupID, TableGroupText FROM DineInTableGroups ORDER BY TableGroupID", conn)
    groups = []
    while not rs.EOF:
        groups.append({
            "id": int(rs.Fields("TableGroupID").Value),
            "name": str(rs.Fields("TableGroupText").Value or "").strip()
        })
        rs.MoveNext()
    rs.Close()
    conn.Close()
    return groups

@with_db_lock
def get_tables():
    conn = get_connection()
    # 1. Fetch active orders grouped by table
    rs_ord = win32com.client.Dispatch("ADODB.Recordset")
    rs_ord.Open("SELECT OrderID, DineInTableID, EmployeeID, GuestNumber, SubTotal, AmountDue FROM OrderHeaders WHERE OrderStatus = '1' ORDER BY OrderID ASC", conn)
    active_orders_map = {}
    while not rs_ord.EOF:
        tid = rs_ord.Fields("DineInTableID").Value
        if tid is not None:
            tid = int(tid)
            if tid not in active_orders_map:
                active_orders_map[tid] = []
            active_orders_map[tid].append({
                "order_id": int(rs_ord.Fields("OrderID").Value),
                "employee_id": int(rs_ord.Fields("EmployeeID").Value or 0),
                "guests": int(rs_ord.Fields("GuestNumber").Value or 0),
                "subtotal": float(rs_ord.Fields("SubTotal").Value or 0),
                "total": float(rs_ord.Fields("AmountDue").Value or 0)
            })
        rs_ord.MoveNext()
    rs_ord.Close()

    # 2. Fetch tables
    rs = win32com.client.Dispatch("ADODB.Recordset")
    rs.Open("SELECT DineInTableID, DineInTableText, TableGroupID, DisplayIndex, MaxGuests FROM DineInTables WHERE DineInTableInActive = False ORDER BY DisplayIndex", conn)
    tables = []
    while not rs.EOF:
        tid = int(rs.Fields("DineInTableID").Value)
        disp_idx = int(rs.Fields("DisplayIndex").Value or 1)
        grid_col = (disp_idx - 1) % 9
        grid_row = (disp_idx - 1) // 9
        orders_for_table = active_orders_map.get(tid, [])
        tables.append({
            "id": tid,
            "number": str(rs.Fields("DineInTableText").Value or str(tid)).strip(),
            "group_id": int(rs.Fields("TableGroupID").Value or 1),
            "display_index": disp_idx,
            "grid_row": grid_row,
            "grid_col": grid_col,
            "max_guests": int(rs.Fields("MaxGuests").Value or 4),
            "is_occupied": len(orders_for_table) > 0,
            "order_count": len(orders_for_table),
            "active_orders": orders_for_table,
            "active_order": orders_for_table[0] if orders_for_table else None
        })
        rs.MoveNext()
    rs.Close()
    conn.Close()
    return tables

@with_db_lock
def get_table_checks(table_id: int) -> Dict[str, Any]:
    conn = get_connection()
    # Get table info
    rs_t = win32com.client.Dispatch("ADODB.Recordset")
    rs_t.Open(f"SELECT DineInTableID, DineInTableText FROM DineInTables WHERE DineInTableID = {table_id}", conn)
    table_text = str(rs_t.Fields("DineInTableText").Value or str(table_id)).strip() if not rs_t.EOF else str(table_id)
    rs_t.Close()
    
    # Query all open orders on this table
    rs_o = win32com.client.Dispatch("ADODB.Recordset")
    rs_o.Open(f"SELECT OrderID FROM OrderHeaders WHERE DineInTableID = {table_id} AND OrderStatus = '1' ORDER BY OrderID ASC", conn)
    order_ids = []
    while not rs_o.EOF:
        order_ids.append(int(rs_o.Fields("OrderID").Value))
        rs_o.MoveNext()
    rs_o.Close()
    conn.Close()
    
    total_checks = len(order_ids)
    checks = []
    for idx, oid in enumerate(order_ids):
        det = get_order_details(oid)
        if det:
            det["check_label"] = f"{idx + 1}/{total_checks}"
            det["check_index"] = idx + 1
            det["total_checks"] = total_checks
            checks.append(det)
            
    return {
        "table_id": table_id,
        "table_number": table_text,
        "total_checks": total_checks,
        "checks": checks
    }

def _convert_pic_path(pic_name: Optional[str]) -> Optional[str]:
    if not pic_name:
        return None
    p = pic_name.replace("\\", "/").strip()
    if not p:
        return None
    base, _ = os.path.splitext(p)
    key = os.path.basename(base).lower().strip()
    if key in IMG_LOOKUP:
        return IMG_LOOKUP[key]
    cand_file = os.path.join(STATIC_IMG_DIR, f"{base}.png")
    if os.path.exists(cand_file):
        return f"{IMG_BASE_URL}/{base}.png"
    return None

def _convert_color_to_hex(val: Optional[int]) -> Optional[str]:
    if val is None or val < 0 or val == 11198973:
        return "#0080ff"
    r = val & 0xFF
    g = (val >> 8) & 0xFF
    b = (val >> 16) & 0xFF
    return f"#{r:02x}{g:02x}{b:02x}"

def _time_in_window(now_hm: int, start_val, stop_val) -> bool:
    """Checks if current minutes-since-midnight `now_hm` is within Aldelo AvailStartTime..AvailStopTime."""
    if start_val is None or stop_val is None:
        return True
    try:
        s_hm = int(start_val.hour) * 60 + int(start_val.minute)
        e_hm = int(stop_val.hour) * 60 + int(stop_val.minute)
    except Exception:
        return True
    if s_hm == e_hm:
        return False
    if s_hm < e_hm:
        return s_hm <= now_hm <= e_hm
    # Crosses midnight
    return now_hm >= s_hm or now_hm <= e_hm

@with_db_lock
def get_menu_groups():
    conn = get_connection()
    now = datetime.now()
    today_wd = now.isoweekday()  # 1=Lunes .. 7=Domingo (igual que Aldelo MenuGroupSchedule.WeekDay)
    now_hm = now.hour * 60 + now.minute

    # 1. Contar productos activos por MenuGroupID para ocultar categorías vacías
    item_counts: Dict[int, int] = {}
    try:
        rs_cnt = win32com.client.Dispatch("ADODB.Recordset")
        rs_cnt.Open(
            "SELECT MenuGroupID, COUNT(*) AS Cnt FROM MenuItems "
            "WHERE MenuItemInActive = False AND DisplayIndex >= 0 "
            "GROUP BY MenuGroupID",
            conn
        )
        while not rs_cnt.EOF:
            gid_c = rs_cnt.Fields("MenuGroupID").Value
            if gid_c is not None:
                item_counts[int(gid_c)] = int(rs_cnt.Fields("Cnt").Value or 0)
            rs_cnt.MoveNext()
        rs_cnt.Close()
    except Exception:
        pass

    # 2. Leer horarios de disponibilidad en MenuGroupSchedule (ej. PROMO LUNES, PROMO MARTES...)
    schedules_by_group: Dict[int, List[tuple]] = {}
    try:
        rs_sch = win32com.client.Dispatch("ADODB.Recordset")
        rs_sch.Open("SELECT MenuGroupID, WeekDay, AvailStartTime, AvailStopTime FROM MenuGroupSchedule", conn)
        while not rs_sch.EOF:
            gid_s = rs_sch.Fields("MenuGroupID").Value
            if gid_s is not None:
                schedules_by_group.setdefault(int(gid_s), []).append((
                    int(rs_sch.Fields("WeekDay").Value or 0),
                    rs_sch.Fields("AvailStartTime").Value,
                    rs_sch.Fields("AvailStopTime").Value
                ))
            rs_sch.MoveNext()
        rs_sch.Close()
    except Exception:
        pass

    rs = win32com.client.Dispatch("ADODB.Recordset")
    rs.Open(
        "SELECT MenuGroupID, MenuGroupText, DisplayIndex, PictureName, ButtonColor, AvailStartTime, AvailStopTime "
        "FROM MenuGroups "
        "WHERE MenuGroupInActive = False AND DisplayIndex >= 0 "
        "ORDER BY DisplayIndex ASC, MenuGroupID ASC",
        conn
    )
    groups = []
    while not rs.EOF:
        gid = int(rs.Fields("MenuGroupID").Value)

        # Ocultar categorías sin productos activos
        if item_counts and item_counts.get(gid, 0) == 0:
            rs.MoveNext()
            continue

        # Verificar horario general en MenuGroups
        g_start = rs.Fields("AvailStartTime").Value
        g_stop = rs.Fields("AvailStopTime").Value
        if g_start is not None and g_stop is not None:
            if not _time_in_window(now_hm, g_start, g_stop):
                rs.MoveNext()
                continue

        # Verificar horario por día de la semana en MenuGroupSchedule
        if gid in schedules_by_group:
            today_rows = [r for r in schedules_by_group[gid] if r[0] == today_wd]
            if not today_rows:
                rs.MoveNext()
                continue
            if not any(_time_in_window(now_hm, r[1], r[2]) for r in today_rows):
                rs.MoveNext()
                continue

        disp_idx = int(rs.Fields("DisplayIndex").Value or 0)
        btn_col = rs.Fields("ButtonColor").Value
        groups.append({
            "id": gid,
            "name": str(rs.Fields("MenuGroupText").Value or "").strip(),
            "display_index": disp_idx,
            "image": _convert_pic_path(rs.Fields("PictureName").Value),
            "color": _convert_color_to_hex(btn_col)
        })
        rs.MoveNext()
    rs.Close()
    conn.Close()
    return groups

@with_db_lock
def get_menu_items(group_id: Optional[int] = None):
    conn = get_connection()
    rs = win32com.client.Dispatch("ADODB.Recordset")
    sql = "SELECT MenuItemID, MenuItemText, MenuGroupID, MenuCategoryID, DisplayIndex, DefaultUnitPrice, PictureName, HasModifierPopUps, ModBuilderTemplateID, MenuItemType, ButtonColor FROM MenuItems WHERE MenuItemInActive = False AND DisplayIndex >= 0"
    if group_id:
        sql += f" AND MenuGroupID = {group_id}"
    sql += " ORDER BY DisplayIndex ASC"
    rs.Open(sql, conn)
    items = []
    while not rs.EOF:
        mtype = int(rs.Fields("MenuItemType").Value or 1)
        disp_idx = int(rs.Fields("DisplayIndex").Value or 0)
        gid = int(rs.Fields("MenuGroupID").Value or 0)
        btn_color = _convert_color_to_hex(rs.Fields("ButtonColor").Value)
        mod_builder_id = int(rs.Fields("ModBuilderTemplateID").Value or 0)
        has_mods = bool(rs.Fields("HasModifierPopUps").Value) or (mod_builder_id > 0)
        
        # En Aldelo POS, la pantalla de ítems SIEMPRE tiene 4 columnas:
        # Columna: disp_idx % 4 (0, 1, 2, 3)
        # Fila: disp_idx // 4 (0..7)
        grid_row = disp_idx // 4
        grid_col = disp_idx % 4

        items.append({
            "id": int(rs.Fields("MenuItemID").Value),
            "name": str(rs.Fields("MenuItemText").Value or "").strip(),
            "group_id": gid,
            "category_id": int(rs.Fields("MenuCategoryID").Value or 0),
            "price": round(float(rs.Fields("DefaultUnitPrice").Value or 0), 2),
            "image": _convert_pic_path(rs.Fields("PictureName").Value),
            "button_color": btn_color,
            "has_modifiers": has_mods,
            "mod_builder_template_id": mod_builder_id,
            "has_choices": (mtype == 2),
            "display_index": disp_idx,
            "grid_row": grid_row,
            "grid_col": grid_col
        })
        rs.MoveNext()
    rs.Close()
    conn.Close()
    return items

@with_db_lock
def get_item_popup_choices(item_id: int) -> List[Dict[str, Any]]:
    conn = get_connection()
    rs = win32com.client.Dispatch("ADODB.Recordset")
    rs.Open(f"SELECT MenuItemID, MenuItemText, MenuItemPopUpChoiceText, DefaultUnitPrice, PictureName, HasModifierPopUps, ModBuilderTemplateID FROM MenuItems WHERE MenuItemPopUpHeaderID = {item_id} AND MenuItemInActive = False ORDER BY MenuItemID ASC", conn)
    choices = []
    while not rs.EOF:
        mb_id = int(rs.Fields("ModBuilderTemplateID").Value or 0)
        choices.append({
            "id": int(rs.Fields("MenuItemID").Value),
            "name": str(rs.Fields("MenuItemText").Value or "").strip(),
            "choice_text": str(rs.Fields("MenuItemPopUpChoiceText").Value or rs.Fields("MenuItemText").Value).strip(),
            "price": round(float(rs.Fields("DefaultUnitPrice").Value or 0), 2),
            "image": _convert_pic_path(rs.Fields("PictureName").Value),
            "has_modifiers": bool(rs.Fields("HasModifierPopUps").Value) or (mb_id > 0),
            "mod_builder_template_id": mb_id
        })
        rs.MoveNext()
    rs.Close()
    conn.Close()
    return choices

@with_db_lock
def get_item_modifiers(item_id: int):
    conn = get_connection()

    # 1. Primero verificar si el producto usa Constructor de Modificadores (ModBuilderTemplates / ModBuilderDetails)
    mod_builder_id = 0
    try:
        rs_mb = win32com.client.Dispatch("ADODB.Recordset")
        rs_mb.Open(f"SELECT ModBuilderTemplateID FROM MenuItems WHERE MenuItemID = {int(item_id)}", conn)
        if not rs_mb.EOF and rs_mb.Fields("ModBuilderTemplateID").Value:
            mod_builder_id = int(rs_mb.Fields("ModBuilderTemplateID").Value)
        rs_mb.Close()
    except Exception:
        mod_builder_id = 0

    if mod_builder_id > 0:
        try:
            rs_t = win32com.client.Dispatch("ADODB.Recordset")
            rs_t.Open(f"SELECT * FROM ModBuilderTemplates WHERE ModBuilderTemplateID = {mod_builder_id}", conn)
            if not rs_t.EOF:
                active_types = []
                for idx in range(1, 9):
                    use_val = rs_t.Fields(f"UseModBuilderType{idx}").Value
                    if bool(use_val):
                        t_name = str(rs_t.Fields(f"Type{idx}Name").Value or f"Tipo {idx}").strip()
                        min_sel = int(rs_t.Fields(f"Type{idx}MinSelect").Value or 0)
                        max_sel = int(rs_t.Fields(f"Type{idx}MaxSelect").Value or 0)
                        active_types.append({
                            "type_num": idx,
                            "title": t_name,
                            "min_select": min_sel,
                            "max_select": max_sel
                        })
                rs_t.Close()

                if active_types:
                    rs_d = win32com.client.Dispatch("ADODB.Recordset")
                    rs_d.Open(
                        f"SELECT d.ModBuilderType, d.DisplayIndex, d.SelectedAsDefault, "
                        f"mm.MenuModifierID, mm.MenuModifierText, mm.AdditionalCost "
                        f"FROM ModBuilderDetails d "
                        f"INNER JOIN MenuModifiers mm ON d.MenuModifierID = mm.MenuModifierID "
                        f"WHERE d.ModBuilderTemplateID = {mod_builder_id} "
                        f"AND (mm.MenuModifierInActive = False OR mm.MenuModifierInActive IS NULL) "
                        f"ORDER BY d.ModBuilderType ASC, d.DisplayIndex ASC, mm.MenuModifierText ASC",
                        conn
                    )
                    by_type: Dict[int, List[Dict[str, Any]]] = {}
                    while not rs_d.EOF:
                        tnum = int(rs_d.Fields("ModBuilderType").Value or 1)
                        cost = rs_d.Fields("AdditionalCost").Value
                        by_type.setdefault(tnum, []).append({
                            "id": int(rs_d.Fields("MenuModifierID").Value),
                            "name": str(rs_d.Fields("MenuModifierText").Value or "").strip(),
                            "cost": round(float(cost), 2) if cost is not None else 0.0,
                            "default": bool(rs_d.Fields("SelectedAsDefault").Value)
                        })
                        rs_d.MoveNext()
                    rs_d.Close()

                    mb_steps = []
                    for tinfo in active_types:
                        opts = by_type.get(tinfo["type_num"], [])
                        if opts:
                            mb_steps.append({
                                "sequence": tinfo["type_num"],
                                "title": tinfo["title"],
                                "min_select": tinfo["min_select"],
                                "max_select": tinfo["max_select"],
                                "is_mod_builder": True,
                                "options": opts
                            })
                    if mb_steps:
                        conn.Close()
                        return mb_steps
            else:
                rs_t.Close()
        except Exception as e:
            print(f"ModBuilder load error (falling back to PopUps): {e}")

    # 2. Fallback: MenuModifierPopUps clásicos
    rs = win32com.client.Dispatch("ADODB.Recordset")
    sql = f"""
    SELECT mmp.PopUpSequenceOrder, mm.MenuModifierID, mm.MenuModifierText, mm.AdditionalCost
    FROM MenuModifierPopUps mmp
    INNER JOIN MenuModifiers mm ON mmp.MenuModifierID = mm.MenuModifierID
    WHERE mmp.MenuItemID = {item_id} AND mm.MenuModifierInActive = False
    ORDER BY mmp.PopUpSequenceOrder, mm.MenuModifierText
    """
    rs.Open(sql, conn)
    steps_dict = {}
    while not rs.EOF:
        seq = int(rs.Fields("PopUpSequenceOrder").Value or 1)
        if seq not in steps_dict:
            steps_dict[seq] = []
        cost = rs.Fields("AdditionalCost").Value
        steps_dict[seq].append({
            "id": int(rs.Fields("MenuModifierID").Value),
            "name": str(rs.Fields("MenuModifierText").Value or "").strip(),
            "cost": round(float(cost), 2) if cost is not None else 0.0
        })
        rs.MoveNext()
    rs.Close()
    conn.Close()
    
    # Format as list of step groups
    steps = []
    for seq in sorted(steps_dict.keys()):
        steps.append({
            "sequence": seq,
            "title": f"Seleccione Modificador #{seq}",
            "is_mod_builder": False,
            "options": steps_dict[seq]
        })
    return steps

@with_db_lock
def get_tax_rate():
    conn = get_connection()
    rs = win32com.client.Dispatch("ADODB.Recordset")
    rs.Open("SELECT TOP 1 SalesTaxRate FROM GeneralSettings", conn)
    rate = float(rs.Fields("SalesTaxRate").Value or 7.5)
    rs.Close()
    conn.Close()
    return rate

@with_db_lock
def get_store_settings() -> Dict[str, Any]:
    """Reads store profile, tax, and auto-gratuity/service charge settings from GeneralSettings in Aldelo DB."""
    conn = get_connection()
    rs = win32com.client.Dispatch("ADODB.Recordset")
    settings = {
        "restaurant_name": "POS T RESTAURANT",
        "premise_address": "",
        "mailing_address": "",
        "phone_number": "",
        "sales_tax_rate": 15.0,
        "guest_receipt_message": "",
        "auto_gratuity_percent": 0.0,
        "auto_gratuity_min_guests": 0,
    }
    try:
        rs.Open("SELECT TOP 1 * FROM GeneralSettings", conn)
        if not rs.EOF:
            def _get(col):
                try:
                    return rs.Fields(col).Value
                except Exception:
                    return None

            rname = _get("RestaurantName")
            if rname and str(rname).strip():
                settings["restaurant_name"] = str(rname).strip()

            paddr = _get("PremiseAddress")
            if paddr and str(paddr).strip():
                settings["premise_address"] = str(paddr).strip()

            maddr = _get("MailingAddress")
            if maddr and str(maddr).strip():
                settings["mailing_address"] = str(maddr).strip()

            phone = _get("PhoneNumber")
            if phone and str(phone).strip():
                settings["phone_number"] = str(phone).strip()

            tax_val = _get("SalesTaxRate")
            if tax_val is not None:
                settings["sales_tax_rate"] = float(tax_val)

            gmsg = _get("GuestReceiptMessage")
            if gmsg and str(gmsg).strip():
                settings["guest_receipt_message"] = str(gmsg).strip()

            ag_pct = _get("AutoGratuityPercent")
            if ag_pct is not None:
                try:
                    settings["auto_gratuity_percent"] = float(ag_pct)
                except Exception:
                    pass

            for min_col in ("AutoGratuityMinGuests", "MinGuestForAutoGratuity", "AutoGratuityGuestCount"):
                mg = _get(min_col)
                if mg is not None:
                    try:
                        settings["auto_gratuity_min_guests"] = int(mg)
                        break
                    except Exception:
                        pass
        rs.Close()
    except Exception as e:
        print(f"[get_store_settings] Note: {e}")
    finally:
        conn.Close()
    return settings

@with_db_lock
def create_order(table_id: int, employee_id: int, guests: int, items: List[Dict[str, Any]], customer_name: Optional[str] = None):
    conn = get_connection()
    tax_rate = get_tax_rate()
    
    # Calculate subtotal
    subtotal = 0.0
    for item in items:
        unit_price = float(item.get("unit_price", 0))
        qty = float(item.get("quantity", 1))
        mod_cost = sum(float(m.get("cost", 0)) for m in item.get("modifiers", []))
        item_total = (unit_price + mod_cost) * qty
        subtotal += item_total
    
    subtotal = round(subtotal, 2)
    tax_amount = round(subtotal * (tax_rate / 100.0), 2)
    total_due = round(subtotal + tax_amount, 2)
    
    conn.BeginTrans()
    try:
        # 1. Insert into OrderHeaders
        rs_h = win32com.client.Dispatch("ADODB.Recordset")
        rs_h.Open("OrderHeaders", conn, 1, 3, 2)
        rs_h.AddNew()
        now = datetime.now()
        # Pasar fecha como string local evita que pywin32/COM la convierta a UTC (+5h en Ecuador)
        rs_h.Fields("OrderDateTime").Value = now.strftime("%Y-%m-%d %H:%M:%S")
        rs_h.Fields("EmployeeID").Value = employee_id
        rs_h.Fields("StationID").Value = get_station_id()
        rs_h.Fields("OrderType").Value = "1" # DineIn
        rs_h.Fields("DineInTableID").Value = table_id
        rs_h.Fields("GuestNumber").Value = guests
        if customer_name and str(customer_name).strip():
            rs_h.Fields("SpecificCustomerName").Value = str(customer_name).strip()[:50]
        rs_h.Fields("SalesTaxRate").Value = tax_rate
        rs_h.Fields("OrderStatus").Value = "1" # Open
        rs_h.Fields("SubTotal").Value = subtotal
        rs_h.Fields("SalesTaxAmountUsed").Value = tax_amount
        rs_h.Fields("AmountDue").Value = total_due
        # Aplicar recargo por servicio (AutoGratuityPercent de Aldelo, ej. 10%) si está configurado para Mesas
        try:
            store_cfg = get_store_settings()
            ag_pct = float(store_cfg.get("auto_gratuity_percent", 0.0) or 0.0)
            ag_min = int(store_cfg.get("auto_gratuity_min_guests", 0) or 0)
            if ag_pct > 0 and (ag_min <= 0 or int(guests or 1) >= ag_min):
                rs_h.Fields("GratuityPercent").Value = ag_pct
        except Exception:
            pass
        rs_h.Fields("ParentOrderID").Value = int(now.strftime("%H%M%S")) # unique order tracking number
        # El comandero imprime directamente a cocina/bar; marcar como ya impresas para que
        # Aldelo POS en la PC Host NO vuelva a imprimir una doble comanda al abrir/editar la mesa.
        rs_h.Fields("Kitchen1AlreadyPrinted").Value = True
        rs_h.Fields("Kitchen2AlreadyPrinted").Value = True
        rs_h.Fields("BarAlreadyPrinted").Value = True
        for extra_col in ("Kitchen3AlreadyPrinted", "Kitchen4AlreadyPrinted", "Kitchen5AlreadyPrinted", "Kitchen6AlreadyPrinted"):
            try:
                rs_h.Fields(extra_col).Value = True
            except Exception:
                pass
        rs_h.Fields("RowGUID").Value = f"{{{str(uuid.uuid4()).upper()}}}"
        rs_h.Update()
        order_id = int(rs_h.Fields("OrderID").Value)
        rs_h.Close()

        # 2. Insert line items into OrderTransactions
        rs_tx = win32com.client.Dispatch("ADODB.Recordset")
        rs_tx.Open("OrderTransactions", conn, 1, 3, 2)
        for item in items:
            rs_tx.AddNew()
            unit_price = float(item.get("unit_price", 0))
            qty = float(item.get("quantity", 1))
            mods = item.get("modifiers", [])
            mod_cost = sum(float(m.get("cost", 0)) for m in mods)
            ext_price = round((unit_price + mod_cost) * qty, 2)

            rs_tx.Fields("OrderID").Value = order_id
            rs_tx.Fields("MenuItemID").Value = int(item["item_id"])
            rs_tx.Fields("MenuItemUnitPrice").Value = unit_price
            rs_tx.Fields("Quantity").Value = qty
            rs_tx.Fields("ExtendedPrice").Value = ext_price
            rs_tx.Fields("TransactionStatus").Value = "1"
            rs_tx.Fields("NotificationStatus").Value = "2"
            rs_tx.Fields("DiscountTaxable").Value = True
            rs_tx.Fields("RemoteOrigRowID").Value = 1
            rs_tx.Fields("GlobalID").Value = "5"
            rs_tx.Fields("RowVer").Value = "Kitchen"
            rs_tx.Fields("RowGUID").Value = f"{{{str(uuid.uuid4()).upper()}}}"

            # Assign up to 20 modifiers if present
            for idx, m in enumerate(mods[:20]):
                mod_slot = idx + 1
                rs_tx.Fields(f"Mod{mod_slot}ID").Value = int(m["id"])
                rs_tx.Fields(f"Mod{mod_slot}Cost").Value = float(m.get("cost", 0))

            rs_tx.Update()
        rs_tx.Close()

        conn.CommitTrans()
        return {
            "success": True,
            "order_id": order_id,
            "subtotal": subtotal,
            "tax": tax_amount,
            "total": total_due,
            "items_count": len(items)
        }
    except Exception as e:
        conn.RollbackTrans()
        raise e
    finally:
        conn.Close()

@with_db_lock
def add_items_to_order(order_id: int, new_items: List[Dict[str, Any]]):
    """Appends new items to an existing order in OrderTransactions and updates OrderHeaders totals."""
    conn = get_connection()
    tax_rate = get_tax_rate()

    # Verificar que la cuenta siga abierta (OrderStatus = '1') para no duplicar/agregar platos a cuentas ya cerradas o pagadas
    rs_chk = win32com.client.Dispatch("ADODB.Recordset")
    rs_chk.Open(f"SELECT OrderStatus FROM OrderHeaders WHERE OrderID = {int(order_id)}", conn)
    if rs_chk.EOF:
        rs_chk.Close()
        conn.Close()
        raise ValueError(f"La orden #{order_id} no existe.")
    st_val = str(rs_chk.Fields("OrderStatus").Value or "").strip()
    rs_chk.Close()
    if st_val != "1":
        conn.Close()
        raise ValueError(f"La orden #{order_id} ya fue cerrada o pagada. No se pueden agregar ítems.")

    conn.BeginTrans()
    try:
        rs_tx = win32com.client.Dispatch("ADODB.Recordset")
        rs_tx.Open("OrderTransactions", conn, 1, 3, 2)
        for item in new_items:
            rs_tx.AddNew()
            unit_price = float(item.get("unit_price", 0))
            qty = float(item.get("quantity", 1))
            mods = item.get("modifiers", [])
            mod_cost = sum(float(m.get("cost", 0)) for m in mods)
            ext_price = round((unit_price + mod_cost) * qty, 2)

            rs_tx.Fields("OrderID").Value = order_id
            rs_tx.Fields("MenuItemID").Value = int(item["item_id"])
            rs_tx.Fields("MenuItemUnitPrice").Value = unit_price
            rs_tx.Fields("Quantity").Value = qty
            rs_tx.Fields("ExtendedPrice").Value = ext_price
            rs_tx.Fields("TransactionStatus").Value = "1"
            rs_tx.Fields("NotificationStatus").Value = "2"
            rs_tx.Fields("DiscountTaxable").Value = True
            rs_tx.Fields("RemoteOrigRowID").Value = 1
            rs_tx.Fields("GlobalID").Value = "5"
            rs_tx.Fields("RowVer").Value = "Kitchen"
            rs_tx.Fields("RowGUID").Value = f"{{{str(uuid.uuid4()).upper()}}}"

            for idx, m in enumerate(mods[:20]):
                mod_slot = idx + 1
                rs_tx.Fields(f"Mod{mod_slot}ID").Value = int(m["id"])
                rs_tx.Fields(f"Mod{mod_slot}Cost").Value = float(m.get("cost", 0))

            rs_tx.Update()
        rs_tx.Close()

        # Recalculate totals across all active items
        rs_sum = win32com.client.Dispatch("ADODB.Recordset")
        rs_sum.Open(f"SELECT SUM(ExtendedPrice) AS SubTot FROM OrderTransactions WHERE OrderID = {order_id} AND TransactionStatus <> '2'", conn)
        subtotal = round(float(rs_sum.Fields("SubTot").Value or 0.0), 2)
        rs_sum.Close()

        tax_amount = round(subtotal * (tax_rate / 100.0), 2)
        total_due = round(subtotal + tax_amount, 2)

        # Update OrderHeaders
        rs_h = win32com.client.Dispatch("ADODB.Recordset")
        rs_h.Open(f"SELECT * FROM OrderHeaders WHERE OrderID = {order_id}", conn, 1, 3)
        if not rs_h.EOF:
            rs_h.Fields("SubTotal").Value = subtotal
            rs_h.Fields("SalesTaxAmountUsed").Value = tax_amount
            rs_h.Fields("AmountDue").Value = total_due
            # Mantener marcados como impresos porque el comandero imprime los nuevos ítems directamente
            rs_h.Fields("Kitchen1AlreadyPrinted").Value = True
            rs_h.Fields("Kitchen2AlreadyPrinted").Value = True
            rs_h.Fields("BarAlreadyPrinted").Value = True
            for extra_col in ("Kitchen3AlreadyPrinted", "Kitchen4AlreadyPrinted", "Kitchen5AlreadyPrinted", "Kitchen6AlreadyPrinted"):
                try:
                    rs_h.Fields(extra_col).Value = True
                except Exception:
                    pass
            rs_h.Update()
        rs_h.Close()

        conn.CommitTrans()
        return {
            "success": True,
            "order_id": order_id,
            "subtotal": subtotal,
            "tax": tax_amount,
            "total": total_due,
            "items_added": len(new_items)
        }
    except Exception as e:
        conn.RollbackTrans()
        raise e
    finally:
        conn.Close()
@with_db_lock
def get_open_orders(order_type: Optional[str] = None, search: Optional[str] = None, search_mode: Optional[str] = "account") -> List[Dict[str, Any]]:
    conn = get_connection()
    rs = win32com.client.Dispatch("ADODB.Recordset")
    
    search_clean = str(search).strip() if search else ""
    
    select_fields = """
        oh.OrderID, oh.OrderDateTime, oh.OrderStatus, oh.OrderType, oh.DineInTableID, dt.DineInTableText, 
        oh.EmployeeID, ef.FirstName, ef.LastName, oh.GuestNumber, oh.SubTotal, oh.SalesTaxAmountUsed, oh.AmountDue,
        oh.ParentOrderID
    """
    from_clause = """
    FROM ((OrderHeaders oh
    LEFT JOIN DineInTables dt ON oh.DineInTableID = dt.DineInTableID)
    LEFT JOIN EmployeeFiles ef ON oh.EmployeeID = ef.EmployeeID)
    """
    
    if search_clean:
        # Búsqueda específica: Buscar entre TODAS las órdenes (abiertas y pagadas/cerradas)
        safe_search = search_clean.replace("'", "''")
        if search_mode == "order":
            if safe_search.isdigit():
                search_int = int(safe_search)
                where_clause = f"WHERE (oh.OrderID = {search_int} OR CStr(oh.OrderID) LIKE '%{safe_search}%')"
                order_by = f"ORDER BY IIf(oh.OrderID = {search_int}, 0, 1), oh.OrderID DESC"
            else:
                where_clause = f"WHERE CStr(oh.OrderID) LIKE '%{safe_search}%'"
                order_by = "ORDER BY oh.OrderID DESC"
        else: # "account" mode (default)
            if safe_search.isdigit():
                search_int = int(safe_search)
                where_clause = f"WHERE (oh.OrderID = {search_int} OR oh.ParentOrderID = {search_int} OR oh.DineInTableID = {search_int} OR dt.DineInTableText LIKE '%{safe_search}%' OR CStr(oh.OrderID) LIKE '%{safe_search}%')"
                order_by = f"ORDER BY IIf(oh.OrderID = {search_int} OR oh.ParentOrderID = {search_int}, 0, 1), oh.OrderID DESC"
            else:
                where_clause = f"WHERE (dt.DineInTableText LIKE '%{safe_search}%' OR ef.FirstName LIKE '%{safe_search}%' OR ef.LastName LIKE '%{safe_search}%' OR CStr(oh.OrderID) LIKE '%{safe_search}%')"
                order_by = "ORDER BY oh.OrderID DESC"

        if order_type and order_type != "all":
            where_clause += f" AND oh.OrderType = '{order_type}'"

        sql = f"SELECT TOP 50 {select_fields} {from_clause} {where_clause} {order_by}"
    else:
        # Sin búsqueda: Mostrar ÚNICAMENTE órdenes abiertas (OrderStatus = '1')
        where_clause = "WHERE oh.OrderStatus = '1'"
        if order_type and order_type != "all":
            where_clause += f" AND oh.OrderType = '{order_type}'"
        sql = f"SELECT {select_fields} {from_clause} {where_clause} ORDER BY oh.OrderID DESC"
    
    rs.Open(sql, conn)
    orders = []
    type_map = {
        "1": "Mesas",
        "2": "Para Llevar",
        "3": "Drive-In",
        "4": "Domicilio",
        "5": "Bar"
    }
    status_map = {
        "1": "Abierta",
        "2": "Pagada",
        "3": "Anulada"
    }
    
    now = datetime.now()
    while not rs.EOF:
        oid = int(rs.Fields("OrderID").Value)
        status_code = str(rs.Fields("OrderStatus").Value or "1").strip()
        status_text = status_map.get(status_code, "Cerrada")
        is_paid = (status_code == "2")

        otype = str(rs.Fields("OrderType").Value or "1").strip()
        otype_text = type_map.get(otype, "Mesas")
        tbl_id = rs.Fields("DineInTableID").Value
        t_text = str(rs.Fields("DineInTableText").Value or tbl_id or "").strip()
        fn = str(rs.Fields("FirstName").Value or "").strip()
        ln = str(rs.Fields("LastName").Value or "").strip()
        emp_name = f"{fn} {ln[:1]}".strip() if ln else fn or "Mesero"
        
        subtotal = float(rs.Fields("SubTotal").Value or 0.0)
        tax = float(rs.Fields("SalesTaxAmountUsed").Value or 0.0)
        amt = float(rs.Fields("AmountDue").Value or 0.0)
        if amt == 0.0 and subtotal > 0:
            amt = subtotal + tax

        odt = rs.Fields("OrderDateTime").Value
        parent_oid = rs.Fields("ParentOrderID").Value or 0
        
        time_str = ""
        elapsed_text = "Transcurrido: Nueva"
        if odt:
            try:
                # Access guarda hora local literal; quitar tzinfo falso de pywin32 en vez de convertir desde UTC
                if isinstance(odt, datetime):
                    dt_obj = odt.replace(tzinfo=None)
                elif hasattr(odt, "year"):
                    dt_obj = datetime(odt.year, odt.month, odt.day, odt.hour, odt.minute, odt.second)
                else:
                    dt_obj = odt
                time_str = dt_obj.strftime("%I:%M %p").lower().replace("am", "a. m.").replace("pm", "p. m.")
                
                if is_paid:
                    elapsed_text = f"Pagada ({dt_obj.strftime('%d/%m/%Y')})"
                elif status_code == "3":
                    elapsed_text = "Anulada"
                else:
                    diff_min = int((now - dt_obj).total_seconds() // 60)
                    if diff_min <= 5:
                        elapsed_text = "Transcurrido: Nueva"
                    elif diff_min >= 60:
                        hrs = diff_min / 60.0
                        elapsed_text = f"Transcurrido: {hrs:.2f} Hora"
                    else:
                        elapsed_text = f"Transcurrido: {diff_min} Minutos"
            except Exception:
                if is_paid:
                    elapsed_text = "Pagada"
        elif is_paid:
            elapsed_text = "Pagada"

        orders.append({
            "order_id": oid,
            "status_code": status_code,
            "status_text": status_text,
            "is_paid": is_paid,
            "order_type": otype_text,
            "order_type_id": otype,
            "table_id": int(tbl_id) if tbl_id else 0,
            "table": t_text,
            "parent_order_id": parent_oid,
            "waiter": emp_name,
            "amount": round(amt, 2),
            "elapsed": elapsed_text,
            "time": time_str,
            "guests": int(rs.Fields("GuestNumber").Value or 1)
        })
        rs.MoveNext()
        
    rs.Close()

    # Calcular número de cuenta (T# / Track Number) idéntico a Aldelo POS (T#1, T#2, T#3, T#4...)
    open_orders_seq = {}
    try:
        rs_seq = win32com.client.Dispatch("ADODB.Recordset")
        rs_seq.Open("SELECT OrderID FROM OrderHeaders WHERE OrderStatus = '1' ORDER BY OrderID ASC", conn)
        seq_idx = 1
        while not rs_seq.EOF:
            oid_val = int(rs_seq.Fields("OrderID").Value)
            open_orders_seq[oid_val] = seq_idx
            seq_idx += 1
            rs_seq.MoveNext()
        rs_seq.Close()
    except Exception:
        pass

    conn.Close()

    for o in orders:
        oid = o.get("order_id")
        acct = open_orders_seq.get(oid, 1)
        o["account_number"] = acct
        o["total_accounts"] = len(open_orders_seq) if open_orders_seq else 1

    return orders

@with_db_lock
def update_order_customer_name(order_id: int, customer_name: str) -> Dict[str, Any]:
    """Updates SpecificCustomerName in OrderHeaders for an existing order."""
    conn = get_connection()
    rs = win32com.client.Dispatch("ADODB.Recordset")
    rs.Open(f"SELECT OrderID, SpecificCustomerName FROM OrderHeaders WHERE OrderID = {int(order_id)}", conn, 1, 3)
    if rs.EOF:
        rs.Close()
        conn.Close()
        raise ValueError(f"Orden #{order_id} no encontrada")
    clean_name = str(customer_name or "").strip()[:50]
    rs.Fields("SpecificCustomerName").Value = clean_name if clean_name else None
    rs.Update()
    rs.Close()
    conn.Close()
    return {"success": True, "order_id": int(order_id), "customer_name": clean_name}

@with_db_lock
def get_order_details(order_id: int) -> Optional[Dict[str, Any]]:
    conn = get_connection()
    rs_h = win32com.client.Dispatch("ADODB.Recordset")
    rs_h.Open(f"""
    SELECT oh.*, dt.DineInTableText, ef.FirstName, ef.LastName
    FROM ((OrderHeaders oh
    LEFT JOIN DineInTables dt ON oh.DineInTableID = dt.DineInTableID)
    LEFT JOIN EmployeeFiles ef ON oh.EmployeeID = ef.EmployeeID)
    WHERE oh.OrderID = {order_id}
    """, conn)
    
    if rs_h.EOF:
        rs_h.Close()
        conn.Close()
        return None
        
    status_code = str(rs_h.Fields("OrderStatus").Value or "1").strip()
    status_map = {"1": "Abierta", "2": "Pagada", "3": "Anulada"}
    status_text = status_map.get(status_code, "Cerrada")
    is_paid = (status_code == "2")

    tax_rate = float(rs_h.Fields("SalesTaxRate").Value or get_tax_rate())
    dt_val = rs_h.Fields("OrderDateTime").Value
    try:
        if isinstance(dt_val, datetime):
            dt_clean = dt_val.replace(tzinfo=None)
        elif hasattr(dt_val, "year"):
            dt_clean = datetime(dt_val.year, dt_val.month, dt_val.day, dt_val.hour, dt_val.minute, dt_val.second)
        else:
            dt_clean = dt_val
        dt_str = dt_clean.strftime("%d/%m/%Y %I:%M %p").lower().replace("am", "a. m.").replace("pm", "p. m.")
    except Exception:
        dt_str = str(dt_val) if dt_val else ""

    otype_raw = str(rs_h.Fields("OrderType").Value or "1").strip()
    type_map = {"1": "Mesas", "2": "Para Llevar", "3": "Drive-In", "4": "Domicilio", "5": "Bar"}
    otype_text = type_map.get(otype_raw, "Mesas")

    fn = str(rs_h.Fields('FirstName').Value or '').strip()
    ln = str(rs_h.Fields('LastName').Value or '').strip()
    waiter_display = f"{fn} {ln[:1]}".strip() if ln else fn or "Oscar"

    subtot = float(rs_h.Fields("SubTotal").Value or 0.0)
    tax_amt = float(rs_h.Fields("SalesTaxAmountUsed").Value or 0.0)
    tot = float(rs_h.Fields("AmountDue").Value or 0.0)
    if tot == 0.0 and subtot > 0:
        tot = subtot + tax_amt

    # Leer recargo por servicio (GratuityPercent / CashGratuity) y sobrecargo (SurchargeAmountUsed) igual que Aldelo/Facturador
    def _opt_float(field_name: str) -> float:
        try:
            v = rs_h.Fields(field_name).Value
            return float(v) if v is not None else 0.0
        except Exception:
            return 0.0

    gratuity_pct = _opt_float("GratuityPercent")
    cash_gratuity = _opt_float("CashGratuity")
    surcharge_amt = round(_opt_float("SurchargeAmountUsed"), 2)
    guests_val = int(rs_h.Fields("GuestNumber").Value or 1)

    if gratuity_pct == 0.0 and cash_gratuity == 0.0 and otype_raw == "1":
        try:
            st_cfg = get_store_settings()
            ag_pct = float(st_cfg.get("auto_gratuity_percent", 0.0) or 0.0)
            ag_min = int(st_cfg.get("auto_gratuity_min_guests", 0) or 0)
            if ag_pct > 0 and (ag_min <= 0 or guests_val >= ag_min):
                gratuity_pct = ag_pct
        except Exception:
            pass

    service_charge = round(cash_gratuity + (subtot * (gratuity_pct / 100.0)), 2)
    total_with_service = round(tot + service_charge, 2)

    st_id = get_station_id()
    try:
        val_st = rs_h.Fields("StationID").Value
        if val_st is not None:
            st_id = int(val_st)
    except Exception:
        pass

    tbl_id = int(rs_h.Fields("DineInTableID").Value or 0)
    acct_num = 1
    tot_accts = 1
    try:
        rs_chk = win32com.client.Dispatch("ADODB.Recordset")
        rs_chk.Open("SELECT OrderID FROM OrderHeaders WHERE OrderStatus = '1' ORDER BY OrderID ASC", conn)
        open_oids = []
        while not rs_chk.EOF:
            open_oids.append(int(rs_chk.Fields("OrderID").Value))
            rs_chk.MoveNext()
        rs_chk.Close()
        if order_id in open_oids:
            acct_num = open_oids.index(order_id) + 1
            tot_accts = len(open_oids)
    except Exception:
        pass

    order_data = {
        "order_id": int(rs_h.Fields("OrderID").Value),
        "station_id": st_id,
        "account_number": acct_num,
        "total_accounts": tot_accts,
        "status_code": status_code,
        "status_text": status_text,
        "is_paid": is_paid,
        "order_datetime": dt_str,
        "order_type": otype_text,
        "table_id": tbl_id,
        "table_text": str(rs_h.Fields("DineInTableText").Value or "").strip(),
        "waiter_id": int(rs_h.Fields("EmployeeID").Value or 0),
        "waiter_name": waiter_display,
        "customer_name": str(rs_h.Fields("SpecificCustomerName").Value or "").strip(),
        "guests": guests_val,
        "tax_rate": tax_rate,
        "subtotal": round(subtot, 2),
        "tax": round(tax_amt, 2),
        "gratuity_percent": gratuity_pct,
        "service_charge": service_charge,
        "surcharge": surcharge_amt,
        "total": total_with_service,
        "items": []
    }
    rs_h.Close()
    
    # Query transactions with ChitName & ReceiptName
    rs_tx = win32com.client.Dispatch("ADODB.Recordset")
    rs_tx.Open(f"""
    SELECT ot.*, mi.MenuItemText, mi.ReceiptName, mi.ChitName
    FROM OrderTransactions ot
    LEFT JOIN MenuItems mi ON ot.MenuItemID = mi.MenuItemID
    WHERE ot.OrderID = {order_id}
    ORDER BY ot.OrderTransactionID
    """, conn)
    
    mod_ids = set()
    raw_txs = []
    while not rs_tx.EOF:
        st = str(rs_tx.Fields("TransactionStatus").Value or "1").strip()
        base_name = str(rs_tx.Fields("MenuItemText").Value or "").strip()
        rec_name = str(rs_tx.Fields("ReceiptName").Value or "").strip()
        chit_name = str(rs_tx.Fields("ChitName").Value or "").strip()
        uprice = float(rs_tx.Fields("MenuItemUnitPrice").Value or 0.0)
        qty = float(rs_tx.Fields("Quantity").Value or 1.0)
        ext_price = float(rs_tx.Fields("ExtendedPrice").Value or (uprice * qty))

        tx = {
            "tx_id": int(rs_tx.Fields("OrderTransactionID").Value),
            "item_id": int(rs_tx.Fields("MenuItemID").Value),
            "name": base_name,
            "receipt_name": rec_name or base_name,
            "chit_name": chit_name or base_name,
            "unit_price": uprice,
            "quantity": qty,
            "total": round(ext_price, 2),
            "cancelled": (st == "2"),
            "mods": []
        }
        for i in range(1, 21):
            try:
                mid = rs_tx.Fields(f"Mod{i}ID").Value
                if mid is not None and str(mid).strip() != "":
                    mid = int(mid)
                    mcost = 0.0
                    try:
                        mcost_val = rs_tx.Fields(f"Mod{i}Cost").Value
                        if mcost_val is not None:
                            mcost = float(mcost_val)
                    except Exception:
                        pass
                    tx["mods"].append({"id": mid, "cost": mcost})
                    mod_ids.add(mid)
            except Exception:
                break
        raw_txs.append(tx)
        rs_tx.MoveNext()
    rs_tx.Close()
    
    # Lookup modifier names
    mod_name_map = {}
    if mod_ids:
        mid_list_str = ",".join(str(m) for m in mod_ids)
        rs_m = win32com.client.Dispatch("ADODB.Recordset")
        rs_m.Open(f"SELECT MenuModifierID, MenuModifierText, ReceiptName, ChitName FROM MenuModifiers WHERE MenuModifierID IN ({mid_list_str})", conn)
        while not rs_m.EOF:
            mid = int(rs_m.Fields("MenuModifierID").Value)
            mtext = str(rs_m.Fields("MenuModifierText").Value or "").strip()
            mrec = str(rs_m.Fields("ReceiptName").Value or "").strip()
            mchit = str(rs_m.Fields("ChitName").Value or "").strip()
            mod_name_map[mid] = {
                "name": mtext,
                "receipt_name": mrec or mtext,
                "chit_name": mchit or mtext
            }
            rs_m.MoveNext()
        rs_m.Close()
        
    for tx in raw_txs:
        order_data["items"].append({
            "tx_id": tx["tx_id"],
            "item_id": tx["item_id"],
            "name": tx["name"],
            "receipt_name": tx["receipt_name"],
            "chit_name": tx["chit_name"],
            "unit_price": tx["unit_price"],
            "quantity": tx["quantity"],
            "total": tx["total"],
            "cancelled": tx["cancelled"],
            "modifiers": [
                {
                    "id": m["id"],
                    "name": mod_name_map.get(m["id"], {}).get("name", f"Mod #{m['id']}"),
                    "receipt_name": mod_name_map.get(m["id"], {}).get("receipt_name", mod_name_map.get(m["id"], {}).get("name", f"Mod #{m['id']}")),
                    "chit_name": mod_name_map.get(m["id"], {}).get("chit_name", mod_name_map.get(m["id"], {}).get("name", f"Mod #{m['id']}")),
                    "cost": m["cost"]
                }
                for m in tx["mods"]
            ]
        })
        
    conn.Close()
    return order_data

def _insert_void_log(conn, order_id: int, tx_id: Optional[int], employee_id: int, reason: str, is_loss: bool, void_amount: float, for_reduction: bool = False):
    """Inserta el registro oficial en OrderVoidLogs de Aldelo."""
    try:
        rs_log = win32com.client.Dispatch("ADODB.Recordset")
        rs_log.Open("OrderVoidLogs", conn, 1, 3, 2)
        rs_log.AddNew()
        rs_log.Fields("OrderID").Value = int(order_id)
        if tx_id is not None:
            rs_log.Fields("OrderTransactionID").Value = int(tx_id)
        rs_log.Fields("EmployeeID").Value = int(employee_id or 1)
        loss_tag = "Perdida" if is_loss else "No perdidas"
        clean_reason = (reason or "").strip()
        full_reason = f"[{loss_tag}] {clean_reason}" if clean_reason else f"[{loss_tag}] Cancelado desde Comandero"
        rs_log.Fields("VoidReason").Value = full_reason[:250]
        rs_log.Fields("VoidDateTime").Value = datetime.now()
        rs_log.Fields("VoidForItemReduction").Value = bool(for_reduction)
        rs_log.Fields("VoidAmount").Value = round(float(void_amount or 0.0), 2)
        rs_log.Fields("RowGUID").Value = f"{{{str(uuid.uuid4()).upper()}}}"
        rs_log.Update()
        rs_log.Close()
    except Exception as log_err:
        print(f"[_insert_void_log] Note: {log_err}")

@with_db_lock
def void_order_transactions(
    order_id: int,
    transaction_ids: List[int],
    employee_id: int = 1,
    reason: str = "",
    is_loss: bool = False
) -> Dict[str, Any]:
    """Marks specified transaction lines as CANCELLED (TransactionStatus='2'), logs to OrderVoidLogs, and recalculates totals."""
    conn = get_connection()
    tax_rate = get_tax_rate()
    conn.BeginTrans()
    try:
        for tx_id in transaction_ids:
            void_amt = 0.0
            try:
                rs_amt = win32com.client.Dispatch("ADODB.Recordset")
                rs_amt.Open(f"SELECT ExtendedPrice FROM OrderTransactions WHERE OrderTransactionID = {int(tx_id)} AND OrderID = {int(order_id)}", conn)
                if not rs_amt.EOF:
                    void_amt = float(rs_amt.Fields("ExtendedPrice").Value or 0.0)
                rs_amt.Close()
            except Exception:
                pass
            conn.Execute(f"UPDATE OrderTransactions SET TransactionStatus = '2', NotificationStatus = '2' WHERE OrderTransactionID = {int(tx_id)} AND OrderID = {int(order_id)}")
            _insert_void_log(conn, order_id, tx_id, employee_id, reason, is_loss, void_amt, for_reduction=False)
        
        # Calculate active subtotal (excluding cancelled lines)
        rs_calc = win32com.client.Dispatch("ADODB.Recordset")
        rs_calc.Open(f"SELECT SUM(ExtendedPrice) AS ActSub FROM OrderTransactions WHERE OrderID = {int(order_id)} AND (TransactionStatus = '1' OR TransactionStatus IS NULL)", conn)
        active_subtotal = float(rs_calc.Fields("ActSub").Value or 0.0)
        rs_calc.Close()
        
        active_subtotal = round(active_subtotal, 2)
        active_tax = round(active_subtotal * (tax_rate / 100.0), 2)
        active_total = round(active_subtotal + active_tax, 2)
        
        conn.Execute(f"""
            UPDATE OrderHeaders 
            SET SubTotal = {active_subtotal}, 
                SalesTaxRate = {tax_rate}, 
                SalesTaxAmountUsed = {active_tax}, 
                AmountDue = {active_total}
            WHERE OrderID = {int(order_id)}
        """)
        conn.CommitTrans()
        conn.Close()
        return {
            "success": True,
            "order_id": order_id,
            "subtotal": active_subtotal,
            "tax": active_tax,
            "total": active_total
        }
    except Exception as e:
        conn.RollbackTrans()
        conn.Close()
        raise e

@with_db_lock
def reduce_order_transaction_qty(
    order_id: int,
    tx_id: int,
    new_qty: Optional[float] = None,
    employee_id: int = 1,
    reason: str = "",
    is_loss: bool = False
) -> Dict[str, Any]:
    """Reduces the quantity of a transaction line (to new_qty or by 1); if <= 0, voids it. Logs to OrderVoidLogs."""
    conn = get_connection()
    tax_rate = get_tax_rate()
    conn.BeginTrans()
    try:
        rs_tx = win32com.client.Dispatch("ADODB.Recordset")
        rs_tx.Open(f"SELECT MenuItemUnitPrice, Quantity, ExtendedPrice, TransactionStatus FROM OrderTransactions WHERE OrderTransactionID = {int(tx_id)} AND OrderID = {int(order_id)}", conn, 1, 3)
        if not rs_tx.EOF:
            old_qty = float(rs_tx.Fields("Quantity").Value or 1.0)
            uprice = float(rs_tx.Fields("MenuItemUnitPrice").Value or 0.0)
            old_ext = float(rs_tx.Fields("ExtendedPrice").Value or (old_qty * uprice))
            target_qty = float(new_qty) if new_qty is not None else (old_qty - 1.0)
            if target_qty >= 1.0:
                new_ext = round(target_qty * uprice, 2)
                void_amt = max(0.0, round(old_ext - new_ext, 2))
                rs_tx.Fields("Quantity").Value = target_qty
                rs_tx.Fields("ExtendedPrice").Value = new_ext
                rs_tx.Update()
                _insert_void_log(conn, order_id, tx_id, employee_id, reason, is_loss, void_amt, for_reduction=True)
            else:
                rs_tx.Fields("TransactionStatus").Value = "2"
                rs_tx.Fields("NotificationStatus").Value = "2"
                rs_tx.Update()
                _insert_void_log(conn, order_id, tx_id, employee_id, reason, is_loss, old_ext, for_reduction=True)
        rs_tx.Close()
        
        # Recalculate
        rs_calc = win32com.client.Dispatch("ADODB.Recordset")
        rs_calc.Open(f"SELECT SUM(ExtendedPrice) AS ActSub FROM OrderTransactions WHERE OrderID = {int(order_id)} AND (TransactionStatus = '1' OR TransactionStatus IS NULL)", conn)
        active_subtotal = float(rs_calc.Fields("ActSub").Value or 0.0)
        rs_calc.Close()
        
        active_subtotal = round(active_subtotal, 2)
        active_tax = round(active_subtotal * (tax_rate / 100.0), 2)
        active_total = round(active_subtotal + active_tax, 2)
        
        conn.Execute(f"""
            UPDATE OrderHeaders 
            SET SubTotal = {active_subtotal}, 
                SalesTaxRate = {tax_rate}, 
                SalesTaxAmountUsed = {active_tax}, 
                AmountDue = {active_total}
            WHERE OrderID = {int(order_id)}
        """)
        conn.CommitTrans()
        conn.Close()
        return {
            "success": True,
            "order_id": order_id,
            "subtotal": active_subtotal,
            "tax": active_tax,
            "total": active_total
        }
    except Exception as e:
        conn.RollbackTrans()
        conn.Close()
        raise e
@with_db_lock
def update_station_printers(
    kitchen_printers: List[Dict[str, Any]], 
    bar_printer: Optional[Dict[str, Any]] = None, 
    receipt_printer: Optional[Dict[str, Any]] = None,
    station_id: Optional[int] = None
):
    if station_id is None:
        station_id = get_station_id()
    pythoncom.CoInitialize()
    conn = get_connection()
    rs = win32com.client.Dispatch("ADODB.Recordset")
    rs.Open(f"SELECT * FROM StationSettings WHERE StationID = {station_id}", conn, 1, 3)
    if not rs.EOF:
        # 1. Impresora de recibos
        if receipt_printer:
            r_name = str(receipt_printer.get("name", "") or "").strip()
            r_type = str(receipt_printer.get("type", "") or "").strip()
            rs.Fields("ReceiptPrinterName").Value = r_name if (r_name and r_name != "No Printer Attached") else "No Printer Attached"
            if r_type and r_type != "None":
                try:
                    rs.Fields("ReceiptPrinterType").Value = int(r_type)
                except Exception:
                    pass

        # 2. Impresoras de cocina (1..6)
        for k in kitchen_printers:
            idx = int(k.get("id", 1))
            title = str(k.get("title", "") or "").strip()
            name = str(k.get("name", "") or "").strip()
            ptype = str(k.get("type", "") or "").strip()
            
            rs.Fields(f"KitchenPrinter{idx}Title").Value = title if title else None
            rs.Fields(f"KitchenPrinter{idx}Name").Value = name if (name and name != "No Printer Attached") else "No Printer Attached"
            try:
                rs.Fields(f"KitchenPrinter{idx}Type").Value = int(ptype) if (ptype and ptype != "None") else 20006
            except Exception:
                rs.Fields(f"KitchenPrinter{idx}Type").Value = 20006
                
        # 3. Impresora de barra
        if bar_printer:
            b_name = str(bar_printer.get("name", "") or "").strip()
            b_type = str(bar_printer.get("type", "") or "").strip()
            rs.Fields("BarPrinterName").Value = b_name if (b_name and b_name != "No Printer Attached") else "No Printer Attached"
            try:
                rs.Fields("BarPrinterType").Value = int(b_type) if (b_type and b_type != "None") else 20006
            except Exception:
                rs.Fields("BarPrinterType").Value = 20006
                
        rs.Update()
    rs.Close()
    conn.Close()
    return True
