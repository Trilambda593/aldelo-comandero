"""
POS T / Aldelo Comandero — Suite Automatizada de Pruebas de Producción
Valida todas las invariantes críticas de pos-t-qa-guard sin requerir un .mdb físico ni impresora física.
Ejecutar: python -m unittest -v tests/test_production_suite.py
"""
import ast
import json
import os
import py_compile
import re
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _read(rel_path: str) -> str:
    with open(os.path.join(ROOT, rel_path), "r", encoding="utf-8") as f:
        return f.read()


class TestStaticInvariantsAndPackaging(unittest.TestCase):
    """1. Compilación Python, config.json limpio y branding POS T sin residuos."""

    def test_all_core_python_files_compile(self):
        py_files = [
            "start.py",
            "installer.py",
            "backend/db.py",
            "backend/main.py",
            "backend/printer.py",
            "backend/virtual_printer.py",
            "backend/paths.py",
        ]
        for rel in py_files:
            full = os.path.join(ROOT, rel)
            py_compile.compile(full, doraise=True)

    def test_config_json_has_no_hardcoded_dev_db_or_station(self):
        cfg = json.loads(_read("config.json"))
        self.assertTrue(cfg.get("auto_registry"), "auto_registry debe estar en True")
        self.assertFalse(cfg.get("database_path"), "config.json no debe traer database_path quemado")
        self.assertNotIn("station_id", cfg, "config.json no debe traer station_id quemado")

    def test_main_py_has_no_undefined_CONFIG_PATH(self):
        src = _read("backend/main.py")
        self.assertNotRegex(src, r"\bCONFIG_PATH\b", "CONFIG_PATH no definido detectado en backend/main.py")

    def test_branding_pos_t_clean_in_ui_and_android(self):
        strings_xml = _read("android-app/app/src/main/res/values/strings.xml")
        self.assertIn(">POS T<", strings_xml)

        manifest = json.loads(_read("static/manifest.json"))
        self.assertEqual(manifest.get("name"), "POS T")
        self.assertEqual(manifest.get("short_name"), "POS T")

        html = _read("static/index.html")
        # Quitar comentarios y tags HTML para revisar solo texto visible
        no_comments = re.sub(r"<!--.*?-->", "", html, flags=re.S)
        visible_text = re.sub(r"<[^>]+>", " ", no_comments)
        self.assertNotRegex(visible_text, r"PORTONES\s+SONESTA", "Texto fijo PORTONES SONESTA encontrado")
        self.assertNotRegex(visible_text, r"\bALDELO\b", "Texto visible 'Aldelo' encontrado en static/index.html")

        java_src = _read("android-app/app/src/main/java/com/aldelo/comandero/MainActivity.java")
        self.assertIn("Servidor POS T (API)", java_src)
        self.assertIn("WebViewAssetLoader", java_src)

    def test_hidden_windows_service_configured(self):
        inst = _read("installer.py")
        self.assertIn("iniciar_servicio_oculto.vbs", inst)
        self.assertIn("wscript.exe", inst)
        start_py = _read("start.py")
        self.assertIn("FreeConsole", start_py)
        self.assertIn("ShowWindow", start_py)


class TestOrderIntegrityAndTimezone(unittest.TestCase):
    """2. Cero doble comanda, sin desfase +5h, idempotencia 12h e impresión asíncrona."""

    def test_db_writes_local_datetime_strings_not_raw_datetime(self):
        db_src = _read("backend/db.py")
        self.assertNotRegex(
            db_src,
            r'Fields\("OrderDateTime"\)\.Value\s*=\s*now\b(?!\.strftime)',
            "OrderDateTime debe guardarse con strftime local para evitar +5h UTC en pywin32",
        )
        self.assertNotRegex(
            db_src,
            r'Fields\("VoidDateTime"\)\.Value\s*=\s*datetime\.now\(\)\s*$',
            "VoidDateTime debe guardarse con strftime local",
        )
        self.assertIn('strftime("%Y-%m-%d %H:%M:%S")', db_src)

    def test_already_printed_flags_true_in_db(self):
        db_src = _read("backend/db.py")
        self.assertNotIn('Fields("Kitchen1AlreadyPrinted").Value = False', db_src)
        self.assertNotIn('Fields("Kitchen2AlreadyPrinted").Value = False', db_src)
        self.assertNotIn('Fields("BarAlreadyPrinted").Value = False', db_src)

    def test_main_py_async_kitchen_print_and_12h_idempotency(self):
        main_src = _read("backend/main.py")
        self.assertIn("_IDEMPOTENCY_TTL_SEC = 43200.0", main_src)
        self.assertIn("threading.Thread(", main_src)
        self.assertIn("GZipMiddleware", main_src)
        self.assertIn("status_code=409", main_src)

    def test_frontend_draft_idempotency_and_zombie_guard(self):
        app_js = _read("static/js/app.js")
        self.assertIn("draftOrderKey", app_js)
        self.assertIn("X-Idempotency-Key", app_js)
        self.assertIn("_isSubmittingOrder", app_js)
        self.assertIn("visibilitychange", app_js)

        net_js = _read("static/js/net-cache.js")
        # /api/info nunca debe estar en cache-first estático
        m = re.search(r"function isCacheableCatalogPath\([^)]*\)\s*\{([^}]*)\}", net_js, re.S)
        self.assertIsNotNone(m)
        self.assertNotIn("/api/info", m.group(1))


class TestCOMLockingAndCleanupAST(unittest.TestCase):
    """3. Auditoría AST: @with_db_lock y try/finally en funciones ADODB."""

    def test_printer_db_functions_are_locked(self):
        tree = ast.parse(_read("backend/printer.py"))
        funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        for fname in ("get_aldelo_station_printers", "_get_items_print_routing"):
            self.assertIn(fname, funcs)
            decs = [ast.unparse(d) for d in funcs[fname].decorator_list]
            self.assertTrue(
                any("with_db_lock" in d for d in decs),
                f"{fname} en backend/printer.py debe llevar @with_db_lock",
            )

    def test_all_db_get_connection_functions_close_in_finally(self):
        src = _read("backend/db.py")
        tree = ast.parse(src)
        missing_finally = []
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name != "get_connection":
                fn_src = ast.get_source_segment(src, node) or ""
                if "get_connection()" in fn_src:
                    has_finally = any(isinstance(sub, ast.Try) and sub.finalbody for sub in ast.walk(node))
                    if not has_finally:
                        missing_finally.append(node.name)
        self.assertEqual(missing_finally, [], f"Funciones sin try/finally cerrando ADODB: {missing_finally}")


class TestRuntimeLogicWithMocks(unittest.TestCase):
    """4. Pruebas funcionales de lógica crítica (impresoras, totales, SQLi, virtual_printer)."""

    @classmethod
    def setUpClass(cls):
        # Inyectar stubs de win32 solo si no existen en el entorno (ej. Linux CI)
        for mod_name in ("win32print", "pythoncom", "win32com", "win32com.client", "winreg"):
            if mod_name not in sys.modules:
                try:
                    __import__(mod_name)
                except ImportError:
                    sys.modules[mod_name] = types.ModuleType(mod_name)

    def test_printer_routing_no_duplicate_kitchen1_and_no_bar_to_receipt(self):
        from backend import printer

        station_cfg = {
            "station_id": 1,
            "receipt": {"title": "Recibos", "name": "EPSON CAJA"},
            "kitchen": [
                {"id": 1, "title": "Cocina 1", "name": "EPSON COCINA 1"},
                {"id": 2, "title": "Cocina 2", "name": "No Printer Attached"},
            ],
            "bar": {"title": "Bar", "name": "No Printer Attached"},
        }
        buckets = {
            "kitchen_1": [{"item_id": 1, "name": "Churrasco", "quantity": 1}],
            "kitchen_2": [{"item_id": 1, "name": "Churrasco", "quantity": 1}],
            "bar": [{"item_id": 2, "name": "Jugo", "quantity": 1}],
        }
        sent_to = []

        with patch.object(printer, "get_station_id", return_value=1), \
             patch.object(printer, "get_aldelo_station_printers", return_value=station_cfg), \
             patch.object(printer, "get_installed_windows_printers", return_value=["EPSON CAJA", "epson cocina 1"]), \
             patch.object(printer, "_get_items_print_routing", return_value=buckets), \
             patch.object(printer, "_send_raw_to_windows", side_effect=lambda p, d: sent_to.append(p)):
            ok = printer.print_ticket("kitchen", "M1", "Carlos", 2, 101, [{"item_id": 1, "name": "Churrasco", "quantity": 1}])

        self.assertTrue(ok)
        # Solo debe imprimir UNA vez en cocina 1 (case-insensitive -> 'epson cocina 1') y NUNCA en 'EPSON CAJA'
        self.assertEqual(sent_to, ["epson cocina 1"])

    def test_guest_check_prints_service_10_and_discounts_and_no_wrong_fallback(self):
        from backend import printer

        order = {
            "order_id": 500,
            "station_id": 7,
            "table_text": "M4",
            "waiter_name": "Ana",
            "guests": 2,
            "order_datetime": "30/12/2026 05:00 p. m.",
            "order_type": "Mesas",
            "subtotal": 20.00,
            "tax": 3.00,
            "tax_rate": 15.0,
            "gratuity_percent": 10.0,
            "service_charge": 2.00,
            "surcharge": 0.0,
            "discount_used": 2.00,
            "cash_discount": 0.0,
            "total": 25.00,
            "items": [
                {"name": "Parrillada", "quantity": 1.5, "unit_price": 14.0, "total": 21.0, "discount_used": 1.0, "modifiers": []},
            ],
        }
        store = {"restaurant_name": "POS T TEST", "sales_tax_rate": 15.0, "guest_receipt_message": ""}
        captured = []

        with patch("backend.db.get_order_details", return_value=order), \
             patch("backend.db.get_store_settings", return_value=store), \
             patch.object(printer, "get_station_id", return_value=7), \
             patch.object(printer, "get_installed_windows_printers", return_value=["EPSON CAJA", "EPSON COCINA"]), \
             patch.object(printer, "resolve_target_printer", return_value="EPSON CAJA"), \
             patch.object(printer, "_send_raw_to_windows", side_effect=lambda p, d: captured.append((p, d))):
            res = printer.print_guest_check(500)

        self.assertTrue(res)
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0][0], "EPSON CAJA")
        ticket_text = captured[0][1].decode("cp850", errors="replace")
        self.assertIn("Servicio (10%):", ticket_text)
        self.assertIn("2.00", ticket_text)
        self.assertIn("25.00", ticket_text)
        self.assertIn("1.5", ticket_text)  # cantidad fraccional no truncada a 1

        # Si falla la impresora de caja, NO debe mandar la precuenta a EPSON COCINA
        calls = []
        with patch("backend.db.get_order_details", return_value=order), \
             patch("backend.db.get_store_settings", return_value=store), \
             patch.object(printer, "get_station_id", return_value=7), \
             patch.object(printer, "get_installed_windows_printers", return_value=["EPSON CAJA", "EPSON COCINA"]), \
             patch.object(printer, "resolve_target_printer", return_value="EPSON CAJA"), \
             patch.object(printer, "_send_raw_to_windows", side_effect=lambda p, d: (calls.append(p), (_ for _ in ()).throw(RuntimeError("Paper out")))):
            res_fail = printer.print_guest_check(500)
        self.assertFalse(res_fail)
        self.assertEqual(calls, ["EPSON CAJA"])

    def test_aldelo_menuitem_notification_official_mapping(self):
        """Verifica que MenuItemNotification siga el enum oficial de Aldelo (2=Kitchen1, 3=Kitchen2, 5=Bar, 1=None)."""
        p_src = _read("backend/printer.py")
        self.assertIn('elif notif == "2":\n                        dests = ["kitchen_1"]', p_src)
        self.assertIn('elif notif == "3":\n                        dests = ["kitchen_2"]', p_src)
        self.assertIn('elif notif == "5":\n                        dests = ["bar"]', p_src)
        self.assertIn('if notif in ("0", "1"):\n                        dests = []', p_src)

    def test_guest_check_all_discount_and_surcharge_scenarios(self):
        """Valida los 6 escenarios de precuenta contra Aldelo: normal, 10% servicio, desc orden, desc efectivo, desc parcial 50% por producto y anulados."""
        from backend import printer

        store = {"restaurant_name": "POS T TEST", "sales_tax_rate": 15.0, "guest_receipt_message": ""}

        def _render(order_dict):
            out = []
            with patch("backend.db.get_order_details", return_value=order_dict), \
                 patch("backend.db.get_store_settings", return_value=store), \
                 patch.object(printer, "get_station_id", return_value=8), \
                 patch.object(printer, "get_installed_windows_printers", return_value=["PRECUENTA"]), \
                 patch.object(printer, "resolve_target_printer", return_value="PRECUENTA"), \
                 patch.object(printer, "_send_raw_to_windows", side_effect=lambda p, d: out.append(d)):
                ok = printer.print_guest_check(order_dict["order_id"])
            self.assertTrue(ok)
            return out[0].decode("cp850", errors="replace")

        # Escenario combinado: 50% descuento por producto (10.00 -> -5.00), desc orden (-1.00), desc efectivo (-0.50), 10% SERVICIO + IVA + item anulado
        combo_order = {
            "order_id": 9001, "station_id": 8, "table_text": "M3", "waiter_name": "Byron",
            "guests": 2, "order_datetime": "31/12/2026 02:00 p. m.", "order_type": "Mesas",
            "subtotal": 13.50, "discount_used": 1.00, "cash_discount": 0.50,
            "tax": 2.03, "tax_rate": 15.0, "surcharge": 1.35, "surcharge_name": "10% SERVICIO",
            "service_charge": 0.0, "gratuity_percent": 0.0, "total": 16.88,
            "items": [
                {"name": "PASTA 50%", "quantity": 1, "unit_price": 10.0, "gross_total": 10.0, "total": 5.0, "discount_used": 5.0, "cancelled": False, "modifiers": []},
                {"name": "PIZZA", "quantity": 1, "unit_price": 10.0, "gross_total": 10.0, "total": 10.0, "discount_used": 0.0, "cancelled": False, "modifiers": [{"name": "Extra Queso", "cost": 0.0}]},
                {"name": "ANULADO", "quantity": 1, "unit_price": 99.0, "gross_total": 99.0, "total": 99.0, "discount_used": 0.0, "cancelled": True, "modifiers": []},
            ],
        }
        txt = _render(combo_order)
        self.assertIn("PASTA 50%", txt)
        self.assertIn("10.00", txt)       # muestra precio bruto 10.00
        self.assertIn("-5.00", txt)       # y descuento parcial -5.00 debajo
        self.assertNotIn("ANULADO", txt)  # ítem anulado nunca se imprime
        self.assertIn("Descuento:", txt)
        self.assertIn("Desc. Efectivo:", txt)
        self.assertIn("Subtotal Neto:", txt)
        self.assertIn("IVA (15.0%):", txt)
        self.assertIn("10% SERVICIO:", txt)
        self.assertNotIn("Recargo:", txt)
        self.assertIn("16.88", txt)

        # Escenario consolidación: dos '1 COPA SANGRIA 5.04' deben agruparse en '2 COPA SANGRIA 10.08'
        dup_order = {
            "order_id": 3509, "station_id": 8, "table_text": "3", "waiter_name": "BYRON",
            "guests": 2, "order_datetime": "31/12/2026 11:53 a. m.", "order_type": "Mesas",
            "subtotal": 80.60, "discount_used": 0.0, "cash_discount": 0.0,
            "tax": 12.09, "tax_rate": 15.0, "surcharge": 8.06, "surcharge_name": "10% SERVICIO",
            "service_charge": 0.0, "gratuity_percent": 0.0, "total": 100.75,
            "items": [
                {"item_id": 10, "name": "COPA SANGRIA", "quantity": 1, "unit_price": 5.04, "total": 5.04, "discount_used": 0.0, "cancelled": False, "modifiers": []},
                {"item_id": 10, "name": "COPA SANGRIA", "quantity": 1, "unit_price": 5.04, "total": 5.04, "discount_used": 0.0, "cancelled": False, "modifiers": []},
            ],
        }
        txt_dup = _render(dup_order)
        self.assertEqual(txt_dup.count("COPA SANGRIA"), 1)
        self.assertIn("2 COPA SANGRIA", txt_dup)
        self.assertIn("10.08", txt_dup)

    def test_virtual_printer_has_index_lock(self):
        vp_src = _read("backend/virtual_printer.py")
        self.assertIn("_index_lock", vp_src)
        self.assertRegex(vp_src, r"threading\.R?Lock\(\)")
        self.assertIn("os.replace(", vp_src)


if __name__ == "__main__":
    unittest.main()
