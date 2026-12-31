import os
import json
import socket
import threading
from datetime import datetime
from typing import Dict, Any, List, Optional
import win32print
import pythoncom
import win32com.client
from backend.db import get_database_path, get_station_id, get_connection, with_db_lock
from backend.paths import get_printer_config_path
from backend.virtual_printer import VIRTUAL_PRINTER_NAME, WINDOWS_VIRTUAL_PRINTER_NAME, render_escpos_to_png

CONFIG_FILE = get_printer_config_path()

_printer_locks_guard = threading.Lock()
_printer_locks: Dict[str, threading.Lock] = {}


def _get_printer_lock(printer_name: str) -> threading.Lock:
    key = (printer_name or "").strip().lower()
    with _printer_locks_guard:
        lock = _printer_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _printer_locks[key] = lock
        return lock


def _safe_close(obj):
    if obj is not None:
        try:
            obj.Close()
        except Exception:
            pass


def _is_valid_printer_name(name: Optional[str]) -> bool:
    if not name:
        return False
    clean = str(name).strip()
    return bool(clean) and clean.lower() != "no printer attached" and clean.lower() != "none"


def _match_installed_printer(name: Optional[str], installed: List[str]) -> Optional[str]:
    """Case-insensitive match against installed Windows printers, returning the canonical Windows name."""
    if not _is_valid_printer_name(name):
        return None
    target_low = str(name).strip().lower()
    installed_map = {str(p).strip().lower(): p for p in installed if p}
    return installed_map.get(target_low)


def _fmt_qty(val: Any) -> str:
    """Formats quantities without truncating fractional values (e.g. 2.0 -> '2', 1.5 -> '1.5')."""
    try:
        q = float(val)
    except Exception:
        return "1"
    if q == int(q):
        return str(int(q))
    return f"{q:g}"


@with_db_lock
def get_aldelo_station_printers(station_id: Optional[int] = None) -> Dict[str, Any]:
    """Reads receipt printer, all 6 kitchen printers and bar printer directly from Aldelo's StationSettings table."""
    if station_id is None:
        station_id = get_station_id()

    pythoncom.CoInitialize()
    printers_info = {
        "station_id": station_id,
        "receipt": {"title": "Impresora de recibos", "name": "No Printer Attached", "type": "20006"},
        "kitchen": [],
        "bar": {"title": "Bar", "name": "No Printer Attached", "type": "20006"}
    }
    conn = None
    rs = None
    try:
        conn = get_connection()
        rs = win32com.client.Dispatch("ADODB.Recordset")
        rs.Open(f"SELECT * FROM StationSettings WHERE StationID = {int(station_id)}", conn)
        if not rs.EOF:
            # 1. Impresora de recibos
            r_name = rs.Fields("ReceiptPrinterName").Value
            r_type = rs.Fields("ReceiptPrinterType").Value
            printers_info["receipt"] = {
                "title": "Impresora de recibos",
                "name": str(r_name).strip() if r_name and str(r_name).strip() != "None" else "No Printer Attached",
                "type": str(r_type).strip() if r_type and str(r_type).strip() != "None" else "20006"
            }

            # 2. Impresoras de cocina 1..6
            for i in range(1, 7):
                k_title = rs.Fields(f"KitchenPrinter{i}Title").Value
                k_name = rs.Fields(f"KitchenPrinter{i}Name").Value
                k_type = rs.Fields(f"KitchenPrinter{i}Type").Value
                
                title_clean = str(k_title).strip() if k_title and str(k_title).strip() != "None" else ("Cocina" if i == 1 else "")
                name_clean = str(k_name).strip() if k_name and str(k_name).strip() != "None" else "No Printer Attached"
                type_clean = str(k_type).strip() if k_type and str(k_type).strip() != "None" else "20006"
                
                printers_info["kitchen"].append({
                    "id": i,
                    "title": title_clean,
                    "name": name_clean,
                    "type": type_clean
                })
            
            # 3. Impresora de bar
            b_name = rs.Fields("BarPrinterName").Value
            b_type = rs.Fields("BarPrinterType").Value
            printers_info["bar"] = {
                "title": "Bar",
                "name": str(b_name).strip() if b_name and str(b_name).strip() != "None" else "No Printer Attached",
                "type": str(b_type).strip() if b_type and str(b_type).strip() != "None" else "20006"
            }
    except Exception as e:
        print(f"Error reading Aldelo StationSettings for Station {station_id}: {e}")
    finally:
        _safe_close(rs)
        _safe_close(conn)
        
    return printers_info

def load_printer_config(station_id: Optional[int] = None) -> Dict[str, Any]:
    aldelo_printers = get_aldelo_station_printers(station_id)
    cfg = {
        "receipt": {"type": "none", "windows_name": "", "ip": "", "port": 9100},
        "kitchen": {"type": "none", "windows_name": "", "ip": "", "port": 9100},
        "bar": {"type": "none", "windows_name": "", "ip": "", "port": 9100}
    }
    
    r = aldelo_printers.get("receipt", {})
    if r.get("name") and r["name"] != "No Printer Attached":
        cfg["receipt"]["type"] = "windows"
        cfg["receipt"]["windows_name"] = r["name"]

    k_list = aldelo_printers.get("kitchen", [])
    for kp in k_list:
        if kp.get("name") and kp["name"] != "No Printer Attached":
            cfg["kitchen"]["type"] = "windows"
            cfg["kitchen"]["windows_name"] = kp["name"]
            break
        
    b = aldelo_printers.get("bar", {})
    if b.get("name") and b["name"] != "No Printer Attached":
        cfg["bar"]["type"] = "windows"
        cfg["bar"]["windows_name"] = b["name"]

    return cfg

def save_printer_config(config: Dict[str, Any]):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

def get_installed_windows_printers() -> List[str]:
    names = [VIRTUAL_PRINTER_NAME]
    try:
        printers = win32print.EnumPrinters(win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS)
        names.extend([p[2] for p in printers])
    except Exception as e:
        print(f"Error enumerating printers: {e}")
    return names

def resolve_target_printer(station_id: Optional[int] = None, role: str = "receipt") -> Optional[str]:
    """
    Resuelve la impresora física adecuada verificando que realmente esté instalada en Windows en este PC
    (coincidencia insensible a mayúsculas/minúsculas) sin cruzar roles peligrosamente
    (p. ej., nunca enviar comandas de Bar a la impresora de Recibos de caja).
    """
    installed = get_installed_windows_printers()
    if not installed:
        return None

    local_st_id = get_station_id()
    local_st = get_aldelo_station_printers(local_st_id)

    def _find_in_station(st_cfg: Dict[str, Any]) -> Optional[str]:
        if role == "receipt":
            return _match_installed_printer(st_cfg.get("receipt", {}).get("name"), installed)
        elif role == "kitchen":
            for kp in st_cfg.get("kitchen", []):
                matched = _match_installed_printer(kp.get("name"), installed)
                if matched:
                    return matched
        elif role == "bar":
            return _match_installed_printer(st_cfg.get("bar", {}).get("name"), installed)
        return None

    # 1. Prioridad: Impresora configurada en la estación activa de este PC
    cand = _find_in_station(local_st)
    if cand:
        return cand

    # 2. Prioridad: Impresora configurada en la estación solicitada (si existe instalada localmente)
    if station_id and station_id != local_st_id:
        req_st = get_aldelo_station_printers(station_id)
        cand = _find_in_station(req_st)
        if cand:
            return cand

    # Para roles de comanda (bar / cocina) NO caer en impresoras de recibos ni impresoras arbitrarias
    if role in ("bar", "kitchen"):
        return None

    # 3. Solo para precuenta/recibo: si no hay impresora de recibos configurada en StationSettings,
    # usar una impresora física instalada que no sea PDF/virtual ni impresora exclusiva de cocina/bar.
    non_receipt_names = set()
    for kp in local_st.get("kitchen", []):
        m = _match_installed_printer(kp.get("name"), installed)
        if m:
            non_receipt_names.add(m.lower())
    mb = _match_installed_printer(local_st.get("bar", {}).get("name"), installed)
    if mb:
        non_receipt_names.add(mb.lower())

    physical = [
        p for p in installed
        if p != VIRTUAL_PRINTER_NAME
        and p.lower() not in non_receipt_names
        and not any(v in p.lower() for v in ["pdf", "xps", "onenote", "anydesk", "fax"])
    ]
    if physical:
        return physical[0]
    return VIRTUAL_PRINTER_NAME if VIRTUAL_PRINTER_NAME in installed else None

def _send_raw_to_windows(printer_name: str, raw_data: bytes):
    # Siempre generar imagen PNG en la Impresora Virtual para vista previa exacta
    try:
        render_escpos_to_png(raw_data, printer_name=printer_name, job_title=f"Ticket ({printer_name})")
    except Exception as ve:
        print(f"Virtual printer render error (non-fatal): {ve}")

    if (printer_name or "").strip().lower() in (
        VIRTUAL_PRINTER_NAME.lower(),
        WINDOWS_VIRTUAL_PRINTER_NAME.lower(),
    ):
        return

    # Resolver nombre canónico de Windows (insensible a mayúsculas)
    installed = get_installed_windows_printers()
    canonical = _match_installed_printer(printer_name, installed) or printer_name

    with _get_printer_lock(canonical):
        hPrinter = win32print.OpenPrinter(canonical)
        doc_started = False
        try:
            win32print.StartDocPrinter(hPrinter, 1, ("Comanda Aldelo", None, "RAW"))
            doc_started = True
            win32print.StartPagePrinter(hPrinter)
            win32print.WritePrinter(hPrinter, raw_data)
            win32print.EndPagePrinter(hPrinter)
            win32print.EndDocPrinter(hPrinter)
            doc_started = False
        except Exception:
            if doc_started:
                try:
                    win32print.AbortPrinter(hPrinter)
                except Exception:
                    pass
            raise
        finally:
            win32print.ClosePrinter(hPrinter)

def _send_raw_to_network(ip: str, port: int, raw_data: bytes):
    try:
        render_escpos_to_png(raw_data, printer_name=f"RED {ip}:{port}", job_title=f"Ticket RED {ip}:{port}")
    except Exception as ve:
        print(f"Virtual printer render error (non-fatal): {ve}")
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(4.0)
    s.connect((ip, port))
    s.sendall(raw_data)
    s.close()

def _enc(text: str) -> bytes:
    """Encodes text to Code Page 850 with fallback for thermal/matrix POS receipt printers."""
    try:
        return text.encode('cp850', errors='replace')
    except Exception:
        return text.encode('ascii', errors='replace')

def _two_col(left: str, right: str, width: int = 40) -> str:
    left = str(left or '').strip()
    right = str(right or '').strip()
    space = width - len(left) - len(right)
    if space < 1:
        left = left[:max(1, width - len(right) - 1)]
        space = 1
    return left + (" " * space) + right + "\n"

def build_esc_pos_ticket(
    title: str,
    table_num: str,
    waiter_name: str,
    guests: int,
    order_id: int,
    items: List[Dict[str, Any]],
    station_id: Optional[int] = None,
    order_type: str = "Mesas",
    is_reorder: bool = False,
    account_number: Optional[int] = None
) -> bytes:
    """Genera la comanda de cocina/bar 100% idéntica al formato oficial de Aldelo POS."""
    if station_id is None:
        station_id = get_station_id()

    ESC = b'\x1b'
    GS = b'\x1d'

    INIT = ESC + b'@'
    SELECT_CP850 = ESC + b't\x02'
    ALIGN_CENTER = ESC + b'a\x01'
    ALIGN_LEFT = ESC + b'a\x00'
    NORMAL_SIZE = ESC + b'!\x00' + GS + b'!\x00'
    DOUBLE_HEIGHT = ESC + b'!\x10' + GS + b'!\x01'
    PAPER_CUT = GS + b'V\x00'
    WIDTH = 40

    # Normalizar título de barra igual que Aldelo original ("BARRA")
    raw_title = (title or "COCINA").strip().upper()
    if raw_title == "BAR":
        raw_title = "BARRA"

    buf = bytearray()
    buf.extend(INIT)
    buf.extend(SELECT_CP850)

    # 1. Cabecera centrada: *** BARRA *** / *** COCINA ***
    buf.extend(ALIGN_CENTER)
    buf.extend(NORMAL_SIZE)
    buf.extend(_enc(f"*** {raw_title} ***\n"))
    buf.extend(ALIGN_LEFT)
    buf.extend(_enc("=" * WIDTH + "\n"))

    # 2. Mesero(a) y Estación
    waiter_clean = (waiter_name or "MESERO").strip()
    buf.extend(_enc(_two_col(f"Mesero(a): {waiter_clean}", f"Estación {station_id}", WIDTH)))

    # 3. Tipo de orden centrado en doble altura (ej. Mesas)
    buf.extend(ALIGN_CENTER)
    buf.extend(DOUBLE_HEIGHT)
    otype_display = str(order_type or "Mesas").strip()
    if is_reorder:
        otype_display = f"{otype_display} (ADICIONAL)"
    buf.extend(_enc(f"{otype_display}\n"))
    buf.extend(NORMAL_SIZE)

    # 4. Fecha (d/m/yyyy) y Hora 24h (HH:MM:SS)
    now = datetime.now()
    date_str = f"{now.day}/{now.month}/{now.year}"
    time_str = now.strftime("%H:%M:%S")
    buf.extend(ALIGN_LEFT)
    buf.extend(_enc(_two_col(date_str, time_str, WIDTH)))
    buf.extend(_enc("=" * WIDTH + "\n"))

    # 5. Mesa en doble altura
    if table_num:
        buf.extend(DOUBLE_HEIGHT)
        buf.extend(_enc(f"Mesa: {table_num}\n"))
        buf.extend(NORMAL_SIZE)
    buf.extend(_enc("-" * WIDTH + "\n"))

    # 6. Platos y modificadores en doble altura (sin asteriscos)
    for it in items:
        if it.get("cancelled"):
            continue
        qty_str = _fmt_qty(it.get('quantity', 1))
        name = (it.get('chit_name') or it.get('name') or '').strip()

        buf.extend(DOUBLE_HEIGHT)
        buf.extend(_enc(f"{qty_str}   {name}\n"))

        mods = it.get('modifiers', [])
        for m in mods:
            m_name = (m.get('chit_name') or m.get('name') or '').strip()
            if m_name:
                buf.extend(_enc(f"      {m_name}\n"))

        inst = it.get("instruction") or it.get("comment") or it.get("note")
        if inst:
            buf.extend(_enc(f"      {str(inst).strip()}\n"))
        buf.extend(NORMAL_SIZE)

    # 7. Pie de comanda idéntico a Aldelo original
    buf.extend(b"\n")
    buf.extend(ALIGN_LEFT)
    buf.extend(_enc("*" * WIDTH + "\n"))
    buf.extend(ALIGN_CENTER)
    if account_number is not None:
        buf.extend(DOUBLE_HEIGHT)
        buf.extend(_enc(f"# de cuenta:  {account_number}\n"))
        buf.extend(NORMAL_SIZE)
    buf.extend(_enc(f"# de Orden: {order_id}\n"))
    buf.extend(ALIGN_LEFT)
    buf.extend(_enc("*" * WIDTH + "\n"))

    buf.extend(b"\n\n\n\n")
    buf.extend(PAPER_CUT)

    return bytes(buf)

@with_db_lock
def _get_items_print_routing(items: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """
    Routes each order item to its exact Aldelo printer destinations ('kitchen_1'..'kitchen_6', 'bar')
    using MenuItems.PrintToKitchen1..6, PrintToBar, MenuItemNotification, and Bar flags.
    """
    item_ids = []
    for it in items:
        iid = it.get("item_id") or it.get("id")
        if iid:
            try:
                item_ids.append(int(iid))
            except Exception:
                pass

    routing_map: Dict[int, List[str]] = {}
    if item_ids:
        conn = None
        rs = None
        try:
            pythoncom.CoInitialize()
            conn = get_connection()
            rs = win32com.client.Dispatch("ADODB.Recordset")
            id_csv = ",".join(str(i) for i in set(item_ids))
            rs.Open(
                f"SELECT MenuItemID, MenuItemNotification, Bar, "
                f"PrintToKitchen1, PrintToKitchen2, PrintToKitchen3, "
                f"PrintToKitchen4, PrintToKitchen5, PrintToKitchen6, PrintToBar "
                f"FROM MenuItems WHERE MenuItemID IN ({id_csv})",
                conn
            )
            while not rs.EOF:
                mid = int(rs.Fields("MenuItemID").Value)
                dests: List[str] = []
                for k in range(1, 7):
                    try:
                        if bool(rs.Fields(f"PrintToKitchen{k}").Value):
                            dests.append(f"kitchen_{k}")
                    except Exception:
                        pass
                try:
                    if bool(rs.Fields("PrintToBar").Value):
                        dests.append("bar")
                except Exception:
                    pass

                # If explicit PrintToKitchen/Bar booleans are all False, use Aldelo's official MenuItemNotification code:
                # 1 = None (No imprimir), 2 = Kitchen 1 (Cocina/Caliente), 3 = Kitchen 2 (Zona Fría/Postres),
                # 4 = Kitchen 1 & 2, 5 = Bar, 6 = Kitchen 1 & Bar, 7 = Kitchen 2 & Bar, 8 = Kitchen 1, 2 & Bar
                if not dests:
                    notif = str(rs.Fields("MenuItemNotification").Value or "").strip()
                    is_bar = bool(rs.Fields("Bar").Value)
                    if notif in ("0", "1"):
                        dests = []  # No imprimir (None / grupos popup)
                    elif notif == "2":
                        dests = ["kitchen_1"]
                    elif notif == "3":
                        dests = ["kitchen_2"]
                    elif notif == "4":
                        dests = ["kitchen_1", "kitchen_2"]
                    elif notif == "5":
                        dests = ["bar"]
                    elif notif == "6":
                        dests = ["kitchen_1", "bar"]
                    elif notif == "7":
                        dests = ["kitchen_2", "bar"]
                    elif notif == "8":
                        dests = ["kitchen_1", "kitchen_2", "bar"]
                    else:
                        dests = ["bar"] if is_bar else ["kitchen_1"]

                routing_map[mid] = dests
                rs.MoveNext()
        except Exception as e:
            print(f"[_get_items_print_routing] Error reading MenuItems routing: {e}")
        finally:
            _safe_close(rs)
            _safe_close(conn)

    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for it in items:
        iid = it.get("item_id") or it.get("id")
        dests = routing_map.get(int(iid), ["kitchen_1"]) if iid else ["kitchen_1"]
        for d in dests:
            buckets.setdefault(d, []).append(it)
    return buckets

def print_ticket(
    target: str,
    table_num: str,
    waiter_name: str,
    guests: int,
    order_id: int,
    items: List[Dict[str, Any]],
    is_reorder: bool = False,
    order_type: str = "Mesas",
    account_number: Optional[int] = None
) -> bool:
    local_st = get_station_id()
    aldelo_st = get_aldelo_station_printers(local_st)
    installed = get_installed_windows_printers()
    printed = False

    if target == "kitchen":
        # Enrutar cada plato exactamente según Aldelo (MenuItemNotification / PrintToKitchen1..6 / PrintToBar)
        buckets = _get_items_print_routing(items)
        kitchen_by_id = {int(kp.get("id", 0)): kp for kp in aldelo_st.get("kitchen", [])}
        bar_cfg = aldelo_st.get("bar", {})

        for dest_key, dest_items in buckets.items():
            if not dest_items:
                continue

            if dest_key == "bar":
                raw_name = bar_cfg.get("name")
                title_clean = bar_cfg.get("title") or "BARRA"
                if not _is_valid_printer_name(raw_name):
                    # Bar sin impresora asignada: NO redirigir a recibos ni a cocina
                    print(f"[print_ticket] Bar sin impresora configurada ('{raw_name}'); omitiendo impresión de barra.")
                    continue
                p_name = _match_installed_printer(raw_name, installed)
                if not p_name:
                    print(f"[print_ticket] Impresora de Bar '{raw_name}' no está instalada en Windows; omitiendo.")
                    continue
            else:
                # kitchen_1 .. kitchen_6
                k_id = int(dest_key.split("_")[1])
                kp = kitchen_by_id.get(k_id, {})
                raw_name = kp.get("name")
                title_clean = kp.get("title") or f"COCINA #{k_id}"
                if not _is_valid_printer_name(raw_name):
                    # Si Kitchen 2..6 (o Kitchen 1) tiene "No Printer Attached", NO redirigir a Cocina 1
                    # (evita doble impresión en Cocina 1 cuando el ítem también imprime en Cocina 1)
                    print(f"[print_ticket] {title_clean} sin impresora configurada ('{raw_name}'); omitiendo.")
                    continue
                p_name = _match_installed_printer(raw_name, installed)
                if not p_name:
                    print(f"[print_ticket] Impresora de {title_clean} '{raw_name}' no está instalada en Windows; omitiendo.")
                    continue

            try:
                raw_data = build_esc_pos_ticket(
                    title=title_clean,
                    table_num=table_num,
                    waiter_name=waiter_name,
                    guests=guests,
                    order_id=order_id,
                    items=dest_items,
                    station_id=local_st,
                    order_type=order_type,
                    is_reorder=is_reorder,
                    account_number=account_number
                )
                _send_raw_to_windows(p_name, raw_data)
                print(f"[print_ticket] Comanda ({title_clean}) impresa exitosamente en '{p_name}' ({len(dest_items)} items)")
                printed = True
            except Exception as e:
                print(f"[print_ticket] Error imprimiendo comanda en {title_clean} ({p_name}): {e}")
        return printed

    elif target == "bar":
        b = aldelo_st.get("bar", {})
        raw_name = b.get("name")
        if not _is_valid_printer_name(raw_name):
            return False
        target_bar = _match_installed_printer(raw_name, installed)

        if target_bar:
            try:
                title_bar = b.get("title") or "BARRA"
                raw_data = build_esc_pos_ticket(
                    title=title_bar,
                    table_num=table_num,
                    waiter_name=waiter_name,
                    guests=guests,
                    order_id=order_id,
                    items=items,
                    station_id=local_st,
                    order_type=order_type,
                    is_reorder=is_reorder,
                    account_number=account_number
                )
                _send_raw_to_windows(target_bar, raw_data)
                print(f"[print_ticket] Comanda de bar impresa exitosamente en '{target_bar}'")
                return True
            except Exception as e:
                print(f"[print_ticket] Error imprimiendo en bar ({target_bar}): {e}")
        return False
        
    return False

def print_cancellation_ticket(
    table_num: str,
    waiter_name: str,
    cancelled_items: List[Dict[str, Any]],
    order_id: Optional[int] = None,
    is_loss: bool = False,
    reason: str = ""
) -> bool:
    """Imprime una notificación de anulación idéntica a Aldelo en las impresoras de cocina."""
    ESC = b'\x1b'
    GS = b'\x1d'
    INIT = ESC + b'@'
    SELECT_CP850 = ESC + b't\x02'
    ALIGN_CENTER = ESC + b'a\x01'
    ALIGN_LEFT = ESC + b'a\x00'
    BOLD_ON = ESC + b'E\x01'
    BOLD_OFF = ESC + b'E\x00'
    DOUBLE_SIZE = ESC + b'!\x30' + GS + b'!\x11'
    DOUBLE_HEIGHT = ESC + b'!\x10' + GS + b'!\x01'
    NORMAL_SIZE = ESC + b'!\x00' + GS + b'!\x00'
    PAPER_CUT = GS + b'V\x00'
    WIDTH = 40
    
    buf = bytearray()
    buf.extend(INIT)
    buf.extend(SELECT_CP850)
    buf.extend(ALIGN_CENTER)
    buf.extend(BOLD_ON + DOUBLE_SIZE)
    buf.extend(_enc("*** ANULACION ***\n"))
    buf.extend(NORMAL_SIZE + BOLD_OFF)
    buf.extend(_enc("=" * WIDTH + "\n"))
    
    buf.extend(ALIGN_LEFT)
    if order_id:
        buf.extend(BOLD_ON + DOUBLE_HEIGHT)
        buf.extend(_enc(f"ORDEN #: {order_id}\n"))
        buf.extend(NORMAL_SIZE + BOLD_OFF)

    table_str = f"MESA: {table_num}"
    waiter_str = f"MESERO: {waiter_name}"
    buf.extend(BOLD_ON)
    buf.extend(_enc(_two_col(table_str, waiter_str, WIDTH)))
    buf.extend(BOLD_OFF)

    now = datetime.now()
    buf.extend(_enc(_two_col(f"FECHA: {now.strftime('%d/%m/%Y')}", f"HORA: {now.strftime('%I:%M %p')}", WIDTH)))
    loss_label = "PERDIDA" if is_loss else "NO PERDIDAS"
    buf.extend(BOLD_ON)
    buf.extend(_enc(f"ESTADO: {loss_label}\n"))
    if reason and reason.strip():
        buf.extend(_enc(f"RAZON: {reason.strip()}\n"))
    buf.extend(BOLD_OFF)
    buf.extend(_enc("-" * WIDTH + "\n"))

    buf.extend(BOLD_ON)
    buf.extend(_enc("** PLATOS ANULADOS / CANCELADOS **\n"))
    buf.extend(_enc("CANT  DESCRIPCION\n"))
    buf.extend(BOLD_OFF)
    buf.extend(_enc("-" * WIDTH + "\n"))

    buf.extend(BOLD_ON + DOUBLE_HEIGHT)
    for it in cancelled_items:
        qty_str = _fmt_qty(it.get('quantity', 1))
        name = it.get('name', '').strip()
        buf.extend(_enc(f" {qty_str:>3}  {name} (ANULADO)\n"))
    buf.extend(NORMAL_SIZE + BOLD_OFF)
    buf.extend(_enc("=" * WIDTH + "\n\n\n\n"))
    buf.extend(PAPER_CUT)
    
    raw_data = bytes(buf)
    local_st = get_station_id()
    station = get_aldelo_station_printers(local_st)
    kitchen_list = station.get("kitchen", [])
    installed = get_installed_windows_printers()

    # Deduplicar impresoras destino (ej. si Cocina 1 y Cocina 2 apuntan a la misma impresora física)
    target_printers: List[str] = []
    seen_low = set()
    for kp in kitchen_list:
        matched = _match_installed_printer(kp.get("name"), installed)
        if matched and matched.lower() not in seen_low:
            seen_low.add(matched.lower())
            target_printers.append(matched)

    printed = False
    for k_printer in target_printers:
        try:
            _send_raw_to_windows(k_printer, raw_data)
            printed = True
        except Exception as e:
            print(f"[print_cancellation_ticket] Error imprimiendo anulación en '{k_printer}': {e}")
    return printed

def print_test_ticket() -> Dict[str, Any]:
    sample_items = [
        {"name": "Chx Fillet Sndwch", "chit_name": "Chx Fillet Sndwch", "quantity": 1, "modifiers": [{"name": "Wheat Bread"}, {"name": "French Fries"}]},
        {"name": "Buffalo Wings", "chit_name": "Buffalo Wings", "quantity": 1, "modifiers": []}
    ]
    k_res = print_ticket("kitchen", "TEST-99", "Mesero Prueba", 2, 9999, sample_items)
    b_res = print_ticket("bar", "TEST-99", "Mesero Prueba", 2, 9999, sample_items)
    return {
        "kitchen": "OK" if k_res else "No configurada o sin conectar",
        "bar": "OK" if b_res else "No configurada"
    }

def print_guest_check(order_id: int, printer_name: Optional[str] = None) -> bool:
    """Imprime la precuenta (Guest Check) idéntica al formato oficial de Aldelo POS."""
    from backend import db
    order = db.get_order_details(order_id)
    if not order:
        return False
        
    store = db.get_store_settings()
    station_id = order.get("station_id") or get_station_id()

    ESC = b'\x1b'
    GS = b'\x1d'
    INIT = ESC + b'@'
    SELECT_CP850 = ESC + b't\x02'
    ALIGN_CENTER = ESC + b'a\x01'
    ALIGN_LEFT = ESC + b'a\x00'
    BOLD_ON = ESC + b'E\x01'
    BOLD_OFF = ESC + b'E\x00'
    DOUBLE_SIZE = ESC + b'!\x30' + GS + b'!\x11'
    DOUBLE_HEIGHT = ESC + b'!\x10' + GS + b'!\x01'
    NORMAL_SIZE = ESC + b'!\x00' + GS + b'!\x00'
    PAPER_CUT = GS + b'V\x00'
    WIDTH = 40
    
    buf = bytearray()
    buf.extend(INIT)
    buf.extend(SELECT_CP850)
    
    # 1. Cabecera oficial del restaurante (GeneralSettings de Aldelo)
    buf.extend(ALIGN_CENTER)
    rest_name = store.get("restaurant_name") or "ALDELO RESTAURANT"
    buf.extend(BOLD_ON + DOUBLE_SIZE)
    buf.extend(_enc(f"{rest_name}\n"))
    buf.extend(NORMAL_SIZE + BOLD_OFF)

    p_addr = (store.get("premise_address") or "").strip()
    if p_addr:
        buf.extend(_enc(f"{p_addr}\n"))

    m_addr = (store.get("mailing_address") or "").strip()
    if m_addr and m_addr.lower() != p_addr.lower():
        buf.extend(_enc(f"{m_addr}\n"))

    phone = store.get("phone_number")
    if phone:
        buf.extend(_enc(f"TEL: {phone}\n"))

    buf.extend(ALIGN_LEFT)
    buf.extend(_enc("-" * WIDTH + "\n"))

    # 2. Subtítulo: PRE-CUENTA
    buf.extend(ALIGN_CENTER)
    buf.extend(BOLD_ON)
    buf.extend(_enc("*** PRE-CUENTA ***\n"))
    buf.extend(BOLD_OFF)
    buf.extend(ALIGN_LEFT)
    buf.extend(_enc("-" * WIDTH + "\n"))
    
    # 3. Metadatos de la comanda
    table_text = order.get("table_text", "N/A")
    waiter_name = order.get("waiter_name", "Mesero")
    guests = order.get("guests", 1)
    dt_str = order.get("order_datetime") or ""
    otype = order.get("order_type", "Mesas")

    now = datetime.now()
    date_part = now.strftime("%d/%m/%Y")
    time_part = now.strftime("%I:%M %p")
    if dt_str:
        parts = dt_str.split(" ", 1)
        if len(parts) == 2:
            date_part = parts[0]
            time_part = parts[1]
        else:
            date_part = dt_str

    buf.extend(_enc(_two_col(f"Mesa: {table_text}", f"Personas: {guests}", WIDTH)))
    buf.extend(_enc(_two_col(f"Mesero: {waiter_name}", f"Estacion: {station_id}", WIDTH)))
    buf.extend(_enc(_two_col(f"Orden #: {order_id}", f"Fecha: {date_part}", WIDTH)))
    buf.extend(_enc(_two_col(f"Hora: {time_part}", f"Tipo: {otype}", WIDTH)))

    # 4. Grilla de items oficial de Aldelo
    buf.extend(_enc("=" * WIDTH + "\n"))
    buf.extend(BOLD_ON)
    buf.extend(_enc("CANT  DESCRIPCION                  TOTAL\n"))
    buf.extend(BOLD_OFF)
    buf.extend(_enc("-" * WIDTH + "\n"))
    
    # Consolidar ítems idénticos igual que Aldelo POS (ej. dos '1 COPA SANGRIA 5.04' -> '2 COPA SANGRIA 10.08')
    # Solo agrupa si coinciden producto, precio unitario, modificadores y si tiene/no tiene descuento por ítem.
    grouped_items: List[Dict[str, Any]] = []
    group_index: Dict[tuple, int] = {}
    for it in order.get("items", []):
        if it.get("cancelled"):
            continue
        qty_f = float(it.get("quantity", 1))
        name = (it.get("receipt_name") or it.get("name") or "").strip()
        uprice = round(float(it.get("unit_price", 0.0) or 0.0), 2)
        it_disc = float(it.get("discount_used", 0.0) or 0.0)
        raw_total = float(it.get("total", uprice * qty_f))
        gross_val = float(it["gross_total"]) if (it_disc > 0 and it.get("gross_total") is not None) else raw_total
        mods = it.get("modifiers", []) or []
        mods_sig = tuple(
            ((m.get("receipt_name") or m.get("name") or "").strip().upper(), round(float(m.get("cost", 0.0) or 0.0), 2))
            for m in mods
        )
        key = (it.get("item_id"), name.upper(), uprice, mods_sig, it_disc > 0)
        if key in group_index:
            g = grouped_items[group_index[key]]
            g["quantity"] = round(g["quantity"] + qty_f, 4)
            g["price"] = round(g["price"] + gross_val, 2)
            g["discount_used"] = round(g["discount_used"] + it_disc, 2)
        else:
            group_index[key] = len(grouped_items)
            grouped_items.append({
                "name": name,
                "quantity": qty_f,
                "price": round(gross_val, 2),
                "discount_used": round(it_disc, 2),
                "modifiers": mods,
            })

    for g in grouped_items:
        qty_f = g["quantity"]
        qty_str = _fmt_qty(qty_f)
        name = g["name"]
        it_disc = g["discount_used"]
        price = g["price"]

        qty_s = f"{qty_str:>4} "  # 5 chars
        pr_s = f"{price:>8.2f}" # 8 chars
        # 40 - 5 - 8 = 27 caracteres para descripción
        name_first = name[:27]
        buf.extend(_enc(f"{qty_s}{name_first:<27}{pr_s}\n"))
        if len(name) > 27:
            buf.extend(_enc(f"     {name[27:54]}\n"))

        # Modificadores
        for m in g["modifiers"]:
            m_name = (m.get("receipt_name") or m.get("name") or "").strip()
            m_cost = float(m.get("cost", 0.0))
            if m_cost > 0:
                m_cost_s = f"{m_cost:>8.2f}"
                m_sub = m_name[:24]
                buf.extend(_enc(f"     - {m_sub:<24}{m_cost_s}\n"))
            else:
                buf.extend(_enc(f"     - {m_name}\n"))

        # Descuento por artículo (si aplica)
        if it_disc > 0:
            disc_s = f"{-it_disc:>8.2f}"
            buf.extend(_enc(f"     - {'Descuento':<24}{disc_s}\n"))
            
    # 5. Totales, Descuentos, Servicio (10% / AutoGratuityPercent), Sobrecargo e Impuesto
    subtotal = float(order.get("subtotal", 0.0))
    discount_used = float(order.get("discount_used", 0.0))
    cash_discount = float(order.get("cash_discount", 0.0))
    tax = float(order.get("tax", 0.0))
    surcharge = float(order.get("surcharge", 0.0))
    surcharge_name = (order.get("surcharge_name") or "10% SERVICIO").strip()
    service_charge = float(order.get("service_charge", 0.0))
    gratuity_pct = float(order.get("gratuity_percent", 0.0))
    total = float(order.get("total", 0.0))
    tax_rate = float(order.get("tax_rate", store.get("sales_tax_rate", 15.0)))
    
    buf.extend(_enc("-" * WIDTH + "\n"))
    if discount_used > 0 or cash_discount > 0:
        gross_sub = round(subtotal + discount_used + cash_discount, 2)
        buf.extend(_enc(_two_col("Subtotal:", f"${gross_sub:>8.2f}", WIDTH)))
        if discount_used > 0:
            buf.extend(_enc(_two_col("Descuento:", f"-${discount_used:>7.2f}", WIDTH)))
        if cash_discount > 0:
            buf.extend(_enc(_two_col("Desc. Efectivo:", f"-${cash_discount:>7.2f}", WIDTH)))
        buf.extend(_enc(_two_col("Subtotal Neto:", f"${subtotal:>8.2f}", WIDTH)))
    else:
        buf.extend(_enc(_two_col("Subtotal:", f"${subtotal:>8.2f}", WIDTH)))
    buf.extend(_enc(_two_col(f"IVA ({tax_rate:.1f}%):", f"${tax:>8.2f}", WIDTH)))
    if surcharge > 0:
        buf.extend(_enc(_two_col(f"{surcharge_name}:", f"${surcharge:>8.2f}", WIDTH)))
    if service_charge > 0:
        srv_lbl = f"Servicio ({gratuity_pct:g}%):" if gratuity_pct > 0 else "Servicio:"
        buf.extend(_enc(_two_col(srv_lbl, f"${service_charge:>8.2f}", WIDTH)))
    buf.extend(_enc("=" * WIDTH + "\n"))
    buf.extend(BOLD_ON + DOUBLE_HEIGHT)
    buf.extend(_enc(_two_col("TOTAL:", f"${total:>8.2f}", WIDTH)))
    buf.extend(NORMAL_SIZE + BOLD_OFF)
    buf.extend(_enc("=" * WIDTH + "\n"))

    # 6. Mensaje de cliente configurado en Aldelo (GuestReceiptMessage / Datos para Factura)
    msg = store.get("guest_receipt_message", "")
    if msg:
        for mline in msg.splitlines():
            buf.extend(_enc(f"{mline}\n"))
        buf.extend(_enc("-" * WIDTH + "\n"))

    # 7. Despedida
    buf.extend(ALIGN_CENTER)
    buf.extend(_enc("*** GRACIAS POR SU VISITA ***\n"))
    buf.extend(_enc("* NO VALIDO COMO FACTURA *\n"))
    buf.extend(b"\n\n\n\n")
    buf.extend(PAPER_CUT)
    
    raw_data = bytes(buf)
    local_st = get_station_id()
    installed = get_installed_windows_printers()
    target_printer = None

    # Si la tablet eligió su propia impresora de precuenta (por dispositivo), usarla sin tocar Aldelo
    if _is_valid_printer_name(printer_name):
        target_printer = _match_installed_printer(printer_name, installed)

    if not target_printer:
        target_printer = resolve_target_printer(station_id=local_st, role="receipt")

    if not target_printer:
        print("[print_guest_check] Error: No se encontró ninguna impresora de recibos instalada en Windows.")
        return False

    try:
        _send_raw_to_windows(target_printer, raw_data)
        print(f"[print_guest_check] Precuenta impresa exitosamente en '{target_printer}' (Orden #{order_id})")
        return True
    except Exception as e:
        print(f"[print_guest_check] Error imprimiendo en '{target_printer}': {e}")
        return False

def print_receipt_test(station_id: Optional[int] = None, printer_name: Optional[str] = None) -> Dict[str, Any]:
    if station_id is None:
        station_id = get_station_id()
    from backend import db
    store = db.get_store_settings()
    installed = get_installed_windows_printers()
    r_name = _match_installed_printer(printer_name, installed)
    if not r_name:
        aldelo_st = get_aldelo_station_printers(station_id)
        r_name = _match_installed_printer(aldelo_st.get("receipt", {}).get("name"), installed)
    if not r_name:
        r_name = resolve_target_printer(station_id=station_id, role="receipt")
    if not r_name:
        return {"success": False, "detail": "No hay impresora de recibos configurada ni instalada"}
            
    ESC = b'\x1b'
    GS = b'\x1d'
    INIT = ESC + b'@'
    SELECT_CP850 = ESC + b't\x02'
    ALIGN_CENTER = ESC + b'a\x01'
    ALIGN_LEFT = ESC + b'a\x00'
    BOLD_ON = ESC + b'E\x01'
    BOLD_OFF = ESC + b'E\x00'
    DOUBLE_SIZE = ESC + b'!\x30' + GS + b'!\x11'
    DOUBLE_HEIGHT = ESC + b'!\x10' + GS + b'!\x01'
    NORMAL_SIZE = ESC + b'!\x00' + GS + b'!\x00'
    PAPER_CUT = GS + b'V\x00'
    WIDTH = 40
    
    buf = bytearray()
    buf.extend(INIT)
    buf.extend(SELECT_CP850)
    buf.extend(ALIGN_CENTER)
    buf.extend(BOLD_ON + DOUBLE_SIZE)
    buf.extend(_enc(f"{store.get('restaurant_name', '21 GRAMOS')}\n"))
    buf.extend(NORMAL_SIZE)
    buf.extend(_enc("*** PRUEBA DE IMPRESION ALDELO ***\n"))
    buf.extend(BOLD_OFF)
    buf.extend(_enc("=" * WIDTH + "\n"))
    buf.extend(ALIGN_LEFT)
    now_str = datetime.now().strftime("%d/%m/%Y %I:%M %p")
    buf.extend(_enc(_two_col(f"Estacion: {station_id}", f"Fecha: {now_str}", WIDTH)))
    buf.extend(_enc(f"Impresora: {r_name}\n"))
    buf.extend(_enc("-" * WIDTH + "\n"))
    buf.extend(_enc("CANT  DESCRIPCION                  TOTAL\n"))
    buf.extend(_enc("-" * WIDTH + "\n"))
    buf.extend(_enc("  1   PLATILLO DE PRUEBA           10.00\n"))
    buf.extend(_enc("  1   BEBIDA DE PRUEBA              2.50\n"))
    buf.extend(_enc("-" * WIDTH + "\n"))
    buf.extend(_enc(_two_col("Subtotal:", "$12.50", WIDTH)))
    tax_r = float(store.get("sales_tax_rate", 15.0))
    tax_v = round(12.50 * (tax_r / 100.0), 2)
    tot_v = round(12.50 + tax_v, 2)
    buf.extend(_enc(_two_col(f"IVA ({tax_r:.1f}%):", f"${tax_v:>8.2f}", WIDTH)))
    buf.extend(_enc("=" * WIDTH + "\n"))
    buf.extend(BOLD_ON + DOUBLE_HEIGHT)
    buf.extend(_enc(_two_col("TOTAL:", f"${tot_v:>8.2f}", WIDTH)))
    buf.extend(NORMAL_SIZE + BOLD_OFF)
    buf.extend(_enc("=" * WIDTH + "\n"))
    buf.extend(ALIGN_CENTER)
    buf.extend(_enc("FORMATO ALDELO CONFIGURADO OK\n\n\n\n"))
    buf.extend(PAPER_CUT)
    
    try:
        _send_raw_to_windows(r_name, bytes(buf))
        return {"success": True, "printer": r_name, "printer_name": r_name}
    except Exception as e:
        return {"success": False, "detail": str(e), "printer": r_name}

def print_table_all_checks(table_id: int, printer_name: Optional[str] = None) -> int:
    from backend import db
    checks_data = db.get_table_checks(table_id)
    count = 0
    for chk in checks_data.get("checks", []):
        if print_guest_check(chk["order_id"], printer_name=printer_name):
            count += 1
    return count
