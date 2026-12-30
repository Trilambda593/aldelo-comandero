import os
import socket
import time
import threading
import hashlib
from typing import List, Optional, Dict, Any
from fastapi import FastAPI, HTTPException, Query, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel

import json
import sys
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from backend.paths import get_static_dir, get_config_path
from backend import db
from backend import printer
from backend import virtual_printer

DEFAULT_UI_BUTTONS = {
    "reorder": False,
    "discounts": True,
    "surcharge": False,
    "hold": True,
    "details": False,
    "weight": False,
    "pager": False,
    "credit": False,
    "discount_order": False,
    "misc": False
}

def get_ui_buttons_config() -> Dict[str, bool]:
    cfg_path = get_config_path()
    result = dict(DEFAULT_UI_BUTTONS)
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                saved = data.get("ui_buttons")
                if isinstance(saved, dict):
                    for k in result.keys():
                        if k in saved:
                            result[k] = bool(saved[k])
        except Exception:
            pass
    return result

def save_ui_buttons_config(buttons: Dict[str, bool]) -> Dict[str, bool]:
    cfg_path = get_config_path()
    data = {}
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
    merged = get_ui_buttons_config()
    for k in merged.keys():
        if k in buttons:
            merged[k] = bool(buttons[k])
    data["ui_buttons"] = merged
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return merged

app = FastAPI(title="Aldelo Comandero Móvil API", version="1.0.0")

# Iniciar receptor TCP/9100 para la impresora virtual de Windows ('ALDELO VIRTUAL 80MM')
virtual_printer.start_virtual_printer_tcp_server("127.0.0.1", 9100)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=500)

STATIC_DIR = get_static_dir()
os.makedirs(STATIC_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
if os.path.exists(os.path.join(STATIC_DIR, "css")):
    app.mount("/css", StaticFiles(directory=os.path.join(STATIC_DIR, "css")), name="css")
if os.path.exists(os.path.join(STATIC_DIR, "js")):
    app.mount("/js", StaticFiles(directory=os.path.join(STATIC_DIR, "js")), name="js")
if os.path.exists(os.path.join(STATIC_DIR, "img")):
    app.mount("/img", StaticFiles(directory=os.path.join(STATIC_DIR, "img")), name="img")

def get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

class PinAuthRequest(BaseModel):
    pin: str
    action: Optional[str] = None

class ModifierItem(BaseModel):
    id: int
    name: str
    cost: float = 0.0

class OrderLineItem(BaseModel):
    item_id: int
    name: str
    unit_price: float
    quantity: float = 1.0
    modifiers: List[ModifierItem] = []
    discount_id: Optional[int] = None

class CreateOrderRequest(BaseModel):
    order_id: Optional[int] = None
    table_id: int
    employee_id: int
    guests: int
    customer_name: Optional[str] = None
    order_discount_id: Optional[int] = None
    cash_discount_amount: Optional[float] = None
    items: List[OrderLineItem]

class CustomerNameRequest(BaseModel):
    customer_name: str = ""

@app.get("/")
def read_root():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))

@app.get("/virtual-printer")
def read_virtual_printer_page():
    return FileResponse(os.path.join(STATIC_DIR, "virtual_printer.html"))

@app.get("/api/virtual-prints")
def api_list_virtual_prints():
    return {"prints": virtual_printer.list_virtual_prints()}

@app.get("/api/virtual-prints/image/{filename}")
def api_get_virtual_print_image(filename: str):
    safe_name = os.path.basename(filename)
    if not safe_name.endswith(".png"):
        raise HTTPException(status_code=400, detail="Archivo inválido")
    fpath = os.path.join(virtual_printer.get_virtual_prints_dir(), safe_name)
    if not os.path.exists(fpath):
        raise HTTPException(status_code=404, detail="Imagen no encontrada")
    return FileResponse(fpath, media_type="image/png")

@app.delete("/api/virtual-prints")
def api_clear_virtual_prints():
    removed = virtual_printer.clear_virtual_prints()
    return {"success": True, "removed": removed}

@app.post("/api/virtual-prints/test")
def api_test_virtual_print():
    raw = printer.build_esc_pos_ticket(
        title="COCINA",
        table_num="MESA 4",
        waiter_name="SOPORTE",
        guests=2,
        order_id=99999,
        items=[
            {"quantity": 2, "name": "HAMBURGUESA 21 GR.", "modifiers": [{"name": "PAPA FRITA H"}, {"name": "SIN CEBOLLA"}]},
            {"quantity": 1, "name": "TOSTADA PESCADO", "modifiers": [{"name": "Acevichado"}]}
        ],
        is_reorder=False,
        order_type="Mesas"
    )
    entry = virtual_printer.render_escpos_to_png(raw, printer_name=virtual_printer.VIRTUAL_PRINTER_NAME, job_title="Prueba Comanda Cocina")
    return {"success": True, "entry": entry}

@app.get("/manifest.json")
def get_manifest():
    return FileResponse(os.path.join(STATIC_DIR, "manifest.json"), media_type="application/manifest+json")

@app.get("/sw.js")
def get_sw():
    return FileResponse(os.path.join(STATIC_DIR, "sw.js"), media_type="application/javascript")

@app.get("/apple-touch-icon.png")
def get_apple_icon():
    return FileResponse(os.path.join(STATIC_DIR, "img", "apple-touch-icon.png"), media_type="image/png")

@app.get("/api/info")
def get_info():
    ip = get_local_ip()
    tax_rate = db.get_tax_rate()
    db_path = db.get_database_path()
    db_name = os.path.basename(db_path)
    station_id = db.get_station_id()
    track_guest_number = db.get_track_guest_number()
    return {
        "status": "online",
        "system": "Aldelo POS Bridge",
        "local_ip": ip,
        "tax_rate": tax_rate,
        "station_id": station_id,
        "track_guest_number": track_guest_number,
        "database_name": db_name,
        "database_path": db_path,
        "mobile_url": f"http://{ip}:8000",
        "ui_buttons": get_ui_buttons_config()
    }

class UiButtonsRequest(BaseModel):
    buttons: Dict[str, bool]

class DatabaseSelectRequest(BaseModel):
    database_path: str = ""
    manual_database_path: bool = True

@app.get("/api/backoffice/databases")
def api_get_backoffice_databases():
    cfg_path = get_config_path()
    current_path = db.get_database_path()
    manual = False
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                manual = bool(cfg.get("manual_database_path", False))
        except Exception:
            pass
    return {
        "current_path": current_path,
        "current_name": os.path.basename(current_path) if current_path else "",
        "manual_database_path": manual,
        "detected": db.get_all_detected_databases(),
    }

@app.post("/api/backoffice/database")
def api_set_backoffice_database(req: DatabaseSelectRequest):
    try:
        cfg_path = get_config_path()
        cfg = {}
        if os.path.exists(cfg_path):
            try:
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
            except Exception:
                cfg = {}

        if not req.manual_database_path:
            cfg["manual_database_path"] = False
            cfg["database_path"] = ""
        else:
            clean_path = (req.database_path or "").strip().strip('"').strip("'")
            if not clean_path or not os.path.isfile(clean_path):
                raise HTTPException(status_code=400, detail=f"No se encontró el archivo .mdb en la ruta: {clean_path}")
            cfg["database_path"] = os.path.normpath(clean_path)
            cfg["manual_database_path"] = True

        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)

        active_path = db.get_database_path()
        return {
            "success": True,
            "current_path": active_path,
            "current_name": os.path.basename(active_path),
            "manual_database_path": bool(cfg.get("manual_database_path", False)),
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/backoffice/ui-buttons")
def api_get_ui_buttons():
    return {"buttons": get_ui_buttons_config()}

@app.post("/api/backoffice/ui-buttons")
def api_save_ui_buttons(req: UiButtonsRequest):
    try:
        saved = save_ui_buttons_config(req.buttons)
        return {"success": True, "buttons": saved}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class VoidItemsRequest(BaseModel):
    transaction_ids: List[int] = []
    reduced_items: List[Dict[str, Any]] = []
    items: List[Dict[str, Any]] = []
    notify_kitchen: bool = False
    table_num: str = ""
    waiter_name: str = ""
    employee_id: int = 1
    is_loss: bool = False
    reason: str = ""

@app.post("/api/orders/{order_id}/void-items")
def void_items(order_id: int, req: VoidItemsRequest):
    try:
        res = {"success": True, "order_id": order_id}
        if req.transaction_ids:
            res = db.void_order_transactions(
                order_id,
                req.transaction_ids,
                employee_id=req.employee_id,
                reason=req.reason,
                is_loss=req.is_loss
            )
        for red in req.reduced_items:
            tx_id = red.get("tx_id")
            new_qty = red.get("new_qty")
            if tx_id is not None:
                res = db.reduce_order_transaction_qty(
                    order_id,
                    int(tx_id),
                    new_qty=new_qty,
                    employee_id=req.employee_id,
                    reason=req.reason,
                    is_loss=req.is_loss
                )
        if req.notify_kitchen and req.items:
            def _bg_cancel_print():
                try:
                    printer.print_cancellation_ticket(
                        req.table_num,
                        req.waiter_name,
                        list(req.items),
                        order_id=order_id,
                        is_loss=req.is_loss,
                        reason=req.reason
                    )
                except Exception as pe:
                    print(f"Non-fatal async cancel printer error (Order #{order_id}): {pe}")
            threading.Thread(target=_bg_cancel_print, daemon=True).start()
        return res
    except PermissionError as pe:
        raise HTTPException(status_code=409, detail=str(pe))
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class ReduceQtyRequest(BaseModel):
    tx_id: int
    new_qty: Optional[float] = None
    item_name: str = ""
    notify_kitchen: bool = False
    table_num: str = ""
    waiter_name: str = ""
    employee_id: int = 1
    is_loss: bool = False
    reason: str = ""

@app.post("/api/orders/{order_id}/reduce-qty")
def reduce_qty(order_id: int, req: ReduceQtyRequest):
    try:
        res = db.reduce_order_transaction_qty(
            order_id,
            req.tx_id,
            new_qty=req.new_qty,
            employee_id=req.employee_id,
            reason=req.reason,
            is_loss=req.is_loss
        )
        if req.notify_kitchen:
            def _bg_reduce_print():
                try:
                    printer.print_cancellation_ticket(
                        req.table_num,
                        req.waiter_name,
                        [{"name": req.item_name, "quantity": 1}],
                        order_id=order_id,
                        is_loss=req.is_loss,
                        reason=req.reason
                    )
                except Exception as pe:
                    print(f"Non-fatal async reduce printer error (Order #{order_id}): {pe}")
            threading.Thread(target=_bg_reduce_print, daemon=True).start()
        return res
    except PermissionError as pe:
        raise HTTPException(status_code=409, detail=str(pe))
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/auth/pin")
def auth_pin(req: PinAuthRequest):
    try:
        emp = db.verify_pin(req.pin, req.action)
        return {
            "success": True,
            "employee": {
                "id": emp["id"],
                "name": f"{emp['first_name']} {emp['last_name']}".strip(),
                "first_name": emp["first_name"],
                "last_name": emp["last_name"],
                "security_level": emp["security_level"],
                "can_serve": emp["can_serve"],
                "is_manager": emp["security_level"] >= 5
            }
        }
    except ValueError as ve:
        raise HTTPException(status_code=401, detail=str(ve))
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/auth/employees-summary")
def get_employees_summary():
    emps = db.get_employees()
    return [
        {
            "id": e["id"],
            "name": f"{e['first_name']} {e['last_name']}".strip(),
            "first_name": e["first_name"],
            "security_level": e["security_level"],
            "can_serve": e["can_serve"],
            "is_manager": e["security_level"] >= 5
        }
        for e in emps
    ]

@app.get("/api/table-groups")
def get_table_groups():
    return db.get_table_groups()

@app.get("/api/tables")
def get_tables():
    return db.get_tables()

@app.get("/api/menu/groups")
def get_menu_groups():
    return db.get_menu_groups()

@app.get("/api/menu/items")
def get_menu_items(group_id: Optional[int] = Query(None)):
    return db.get_menu_items(group_id)

@app.get("/api/menu/items/{item_id}/modifiers")
def get_modifiers(item_id: int):
    return db.get_item_modifiers(item_id)

@app.get("/api/menu/items/{item_id}/choices")
def get_choices(item_id: int):
    return db.get_item_popup_choices(item_id)

@app.get("/api/recall-orders")
def get_recall_orders(
    type_filter: Optional[str] = Query(None), 
    search: Optional[str] = Query(None),
    search_mode: Optional[str] = Query("account")
):
    return db.get_open_orders(order_type=type_filter, search=search, search_mode=search_mode)

@app.get("/api/orders/{order_id}")
def get_order(order_id: int):
    order = db.get_order_details(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    return order
def get_printers_config():
    cfg = printer.load_printer_config()
    installed = printer.get_installed_windows_printers()
    return {
        "config": cfg,
        "installed_printers": installed
    }

class ReceiptStationItem(BaseModel):
    title: str = "Impresora de recibos"
    name: str = "No Printer Attached"
    type: str = "20006"

class KitchenStationItem(BaseModel):
    id: int
    title: str = ""
    name: str = "No Printer Attached"
    type: str = "20006"

class BarStationItem(BaseModel):
    title: str = "Bar"
    name: str = "No Printer Attached"
    type: str = "20006"

class BackOfficePrinterSaveRequest(BaseModel):
    station_id: Optional[int] = None
    receipt_printer: Optional[ReceiptStationItem] = None
    kitchen_printers: List[KitchenStationItem] = []
    bar_printer: Optional[BarStationItem] = None

@app.get("/api/backoffice/printers")
def get_backoffice_printers(station_id: Optional[int] = Query(None)):
    active_station = db.get_station_id()
    target_station = station_id if station_id is not None else active_station
    aldelo_st = printer.get_aldelo_station_printers(station_id=target_station)
    installed = printer.get_installed_windows_printers()
    available_stations = db.get_all_station_ids()
    presets = [
        {"id": "20015", "name": "Epson TM-T88II/III Large Font Autocut"},
        {"id": "20035", "name": "Epson TM-U200 Large Font Autocut"},
        {"id": "20006", "name": "Epson TM-U200 Small Font Autocut"},
        {"id": "20021", "name": "Epson TM-U200 Small Font"},
        {"id": "20014", "name": "Epson TM-T88 Autocut"},
        {"id": "20001", "name": "Epson Small Font Autocut"},
        {"id": "20002", "name": "Epson TM-T88II/III Large Font Autocut"},
        {"id": "20005", "name": "Epson TM-U200 Small Font"},
        {"id": "20007", "name": "Epson TM-U200 Large Font"},
        {"id": "20008", "name": "Epson TM-U200 Large Font Autocut"},
        {"id": "30001", "name": "Star Micronics Autocut"},
        {"id": "10001", "name": "Generica / Texto Plano ESC-POS"}
    ]
    return {
        "active_station_id": active_station,
        "selected_station_id": target_station,
        "available_stations": available_stations,
        "current": aldelo_st,
        "installed_printers": installed,
        "presets": presets
    }

@app.post("/api/backoffice/printers")
def save_backoffice_printers(req: BackOfficePrinterSaveRequest):
    try:
        k_list = [k.dict() for k in req.kitchen_printers]
        b_dict = req.bar_printer.dict() if req.bar_printer else None
        r_dict = req.receipt_printer.dict() if req.receipt_printer else None
        target_station = req.station_id if req.station_id is not None else db.get_station_id()
        db.update_station_printers(
            kitchen_printers=k_list,
            bar_printer=b_dict,
            receipt_printer=r_dict,
            station_id=target_station
        )
        return {"success": True, "station_id": target_station}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/printers/test-receipt")
def test_receipt_printer(
    station_id: Optional[int] = Query(None),
    printer_name: Optional[str] = Query(None),
):
    res = printer.print_receipt_test(station_id=station_id, printer_name=printer_name)
    return res

@app.post("/api/printers/config")
def save_printers_config(cfg: Dict[str, Any]):
    printer.save_printer_config(cfg)
    return {"success": True}

@app.post("/api/printers/test")
def test_printers():
    res = printer.print_test_ticket()
    return {"results": res}

class CombineOrdersRequest(BaseModel):
    source_order_ids: List[int]

@app.post("/api/orders/{order_id}/combine")
def combine_orders_endpoint(order_id: int, req: CombineOrdersRequest):
    try:
        return db.combine_orders(order_id, req.source_order_ids)
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class TransferTableRequest(BaseModel):
    table_id: int = 0
    order_type: str = "1"  # "1"=Mesas, "2"=Para Llevar, "3"=Pedidos

@app.post("/api/orders/{order_id}/transfer-table")
def transfer_order_table_endpoint(order_id: int, req: TransferTableRequest):
    try:
        return db.transfer_order_table(order_id, table_id=req.table_id, order_type=req.order_type)
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class SplitOrderRequest(BaseModel):
    splits: List[List[int]]  # list of new checks, each containing transaction IDs to move

@app.post("/api/orders/{order_id}/split")
def split_order_endpoint(order_id: int, req: SplitOrderRequest):
    try:
        return db.split_order(order_id, req.splits)
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class ApplyDiscountRequest(BaseModel):
    mode: str  # "order" | "item" | "cash"
    discount_id: Optional[int] = None
    cash_amount: Optional[float] = None
    tx_id: Optional[int] = None
    employee_id: int = 1

@app.get("/api/discounts")
def get_discounts():
    try:
        return db.get_discounts()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/orders/{order_id}/discount")
def apply_discount(order_id: int, req: ApplyDiscountRequest):
    try:
        return db.apply_order_discount(
            order_id=order_id,
            mode=req.mode,
            discount_id=req.discount_id,
            cash_amount=req.cash_amount,
            tx_id=req.tx_id,
            employee_id=req.employee_id
        )
    except PermissionError as pe:
        raise HTTPException(status_code=409, detail=str(pe))
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/modifiers")
def get_all_modifiers():
    try:
        return db.get_all_modifiers()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/tables/{table_id}/checks")
def get_table_checks(table_id: int):
    return db.get_table_checks(table_id)

@app.post("/api/orders/{order_id}/print-check")
def print_check(order_id: int, printer_name: Optional[str] = Query(None)):
    result: Dict[str, Any] = {"done": False, "success": False}

    def _run():
        try:
            result["success"] = bool(printer.print_guest_check(order_id, printer_name=printer_name))
        except Exception as pe:
            print(f"[print_check] Non-fatal async print error (Order #{order_id}): {pe}")
            result["success"] = False
        finally:
            result["done"] = True

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(timeout=8.0)
    if result["done"]:
        return {"success": result["success"]}
    # Si la impresora está lenta en cola, responder sin colgar la tablet
    return {"success": True, "queued": True}

@app.post("/api/tables/{table_id}/print-all-checks")
def print_all_checks(table_id: int, printer_name: Optional[str] = Query(None)):
    checks_data = db.get_table_checks(table_id)
    total_checks = len(checks_data.get("checks", []))
    result: Dict[str, Any] = {"done": False, "count": 0}

    def _run():
        try:
            result["count"] = int(printer.print_table_all_checks(table_id, printer_name=printer_name))
        except Exception as pe:
            print(f"[print_all_checks] Non-fatal async print error (Table #{table_id}): {pe}")
            result["count"] = 0
        finally:
            result["done"] = True

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(timeout=10.0)
    if result["done"]:
        return {"success": (result["count"] > 0 or total_checks == 0), "count": result["count"]}
    return {"success": True, "count": total_checks, "queued": True}

@app.post("/api/orders/{order_id}/customer-name")
def set_order_customer_name(order_id: int, req: CustomerNameRequest):
    try:
        return db.update_order_customer_name(order_id, req.customer_name)
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

_order_dedup_lock = threading.Lock()
_order_idempotency_cache: Dict[str, Dict[str, Any]] = {}
_order_signature_cache: Dict[str, Dict[str, Any]] = {}
# 12 horas de idempotencia por clave de borrador: impide que un reenvío tardío (ej. horas después) duplique una orden
_IDEMPOTENCY_TTL_SEC = 43200.0
# 45 segundos de protección por firma exacta de comanda (cubre timeouts/doble toque incluso sin clave)
_SIGNATURE_TTL_SEC = 45.0


def _prune_dedup_caches(now_ts: float):
    for k in [k for k, v in _order_idempotency_cache.items() if now_ts - v["ts"] > _IDEMPOTENCY_TTL_SEC]:
        _order_idempotency_cache.pop(k, None)
    for k in [k for k, v in _order_signature_cache.items() if now_ts - v["ts"] > _SIGNATURE_TTL_SEC]:
        _order_signature_cache.pop(k, None)


def _compute_order_signature(req: CreateOrderRequest, items_dict: List[Dict[str, Any]]) -> str:
    raw = json.dumps(
        {
            "order_id": req.order_id,
            "table_id": req.table_id,
            "employee_id": req.employee_id,
            "guests": req.guests,
            "order_discount_id": req.order_discount_id,
            "cash_discount_amount": req.cash_discount_amount,
            "items": items_dict,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@app.post("/api/orders")
def post_order(
    req: CreateOrderRequest,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
):
    if not req.items:
        raise HTTPException(status_code=400, detail="La orden no contiene ningún ítem")

    items_dict = [it.dict() for it in req.items]
    idem_key = (x_idempotency_key or "").strip()
    sig_key = _compute_order_signature(req, items_dict)

    # Protección atómica contra doble comanda por doble clic o reintento de Wi-Fi
    with _order_dedup_lock:
        now_ts = time.time()
        _prune_dedup_caches(now_ts)

        if idem_key and idem_key in _order_idempotency_cache:
            cached = _order_idempotency_cache[idem_key]
            if cached.get("response") is not None:
                return cached["response"]
            raise HTTPException(status_code=409, detail="Comanda en proceso, espere un momento")

        if sig_key in _order_signature_cache:
            cached = _order_signature_cache[sig_key]
            if cached.get("response") is not None:
                return cached["response"]
            raise HTTPException(status_code=409, detail="Comanda duplicada detectada en curso")

        if idem_key:
            _order_idempotency_cache[idem_key] = {"ts": now_ts, "response": None}
        _order_signature_cache[sig_key] = {"ts": now_ts, "response": None}

    try:
        if req.order_id:
            res = db.add_items_to_order(req.order_id, items_dict)
            if req.customer_name is not None:
                db.update_order_customer_name(req.order_id, req.customer_name)
            target_order_id = req.order_id
        else:
            res = db.create_order(
                table_id=req.table_id,
                employee_id=req.employee_id,
                guests=req.guests,
                items=items_dict,
                customer_name=req.customer_name,
                order_discount_id=req.order_discount_id,
                cash_discount_amount=req.cash_discount_amount,
            )
            target_order_id = res["order_id"]

        # Imprimir comanda a cocina/bar EN SEGUNDO PLANO para que la tablet reciba 200 OK al instante (<300ms)
        # y jamás haga timeout esperando una impresora lenta, desconectada o sin papel.
        def _bg_print_kitchen(oid: int, t_id: int, g_count: int, items_copy: List[Dict[str, Any]], is_reord: bool):
            try:
                det = db.get_order_details(oid)
                table_num = det.get("table_text") if det else str(t_id)
                waiter_name = det.get("waiter_name") if det else "Mesero"
                order_type = det.get("order_type", "Mesas") if det else "Mesas"
                account_number = det.get("account_number") if det else None

                printer.print_ticket(
                    target="kitchen",
                    table_num=table_num,
                    waiter_name=waiter_name,
                    guests=g_count,
                    order_id=oid,
                    items=items_copy,
                    is_reorder=is_reord,
                    order_type=order_type,
                    account_number=account_number
                )
            except Exception as pe:
                print(f"Non-fatal async printer error (Order #{oid}): {pe}")

        threading.Thread(
            target=_bg_print_kitchen,
            args=(target_order_id, req.table_id, req.guests, list(items_dict), req.order_id is not None),
            daemon=True,
        ).start()

        with _order_dedup_lock:
            done_ts = time.time()
            if idem_key:
                _order_idempotency_cache[idem_key] = {"ts": done_ts, "response": res}
            _order_signature_cache[sig_key] = {"ts": done_ts, "response": res}

        return res
    except ValueError as ve:
        with _order_dedup_lock:
            if idem_key and _order_idempotency_cache.get(idem_key, {}).get("response") is None:
                _order_idempotency_cache.pop(idem_key, None)
            if _order_signature_cache.get(sig_key, {}).get("response") is None:
                _order_signature_cache.pop(sig_key, None)
        raise HTTPException(status_code=409, detail=str(ve))
    except Exception as e:
        with _order_dedup_lock:
            if idem_key and _order_idempotency_cache.get(idem_key, {}).get("response") is None:
                _order_idempotency_cache.pop(idem_key, None)
            if _order_signature_cache.get(sig_key, {}).get("response") is None:
                _order_signature_cache.pop(sig_key, None)
        raise HTTPException(status_code=500, detail=str(e))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
