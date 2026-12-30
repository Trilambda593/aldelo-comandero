---
name: pos-t-qa-guard
description: >-
  Auditoría preventiva y checklist obligatorio antes de publicar cambios en POS T /
  aldelo-comandero (Backend Access/ADODB, Impresoras, Servicio Windows EXE y APK Android).
  Usar siempre antes de subir cambios a main, al corregir bugs o al agregar funciones nuevas
  para evitar regresiones de doble comanda, desfases horarios, bloqueos de impresora o fallos visuales.
---

# POS T / Aldelo Comandero — Skill de Auditoría y Prevención de Fallos

Ejecuta esta verificación completa antes de hacer `push` a `main` o generar nuevos builds (`POS-T.apk` / `InstaladorServicioAldelo.exe`).

## 1. Integridad de Órdenes y Cero Duplicados (Crítico)
- **Idempotencia de 12 h:** confirmar que `static/js/app.js` mantiene una única `draftOrderKey` por borrador de comanda, la envía en `X-Idempotency-Key` y solo la reinicia al completar o descartar el borrador.
- **Borradores zombi:** confirmar que `visibilitychange` y `submitOrderToKitchen` descartan borradores inactivos `> 25 min` y bloquean doble toque (`_isSubmittingOrder`).
- **Cuentas cerradas:** confirmar que `db.add_items_to_order` verifica `OrderStatus == '1'` y rechaza (`HTTP 409`) cualquier intento de agregar ítems a cuentas pagadas (`'2'`) o anuladas (`'3'`).
- **Cero doble comanda con PC Host:** confirmar que `create_order` y `add_items_to_order` marcan `Kitchen1..6AlreadyPrinted = True` y `BarAlreadyPrinted = True`.
- **Impresión asíncrona:** confirmar que `POST /api/orders` ejecuta `printer.print_ticket(...)` en un hilo `daemon=True` para responder `200 OK` en `< 500 ms` aunque una impresora esté lenta o sin papel.

## 2. Base de Datos Access (`.mdb`), Fechas y Auto-Detección
- **Concurrencia y fugas COM:** toda función que abra `ADODB.Connection` debe llevar `@with_db_lock` y cerrar `rs.Close()` y `conn.Close()` en `try/finally`.
- **Zona horaria (`OrderDateTime`):**
  - Al **escribir** en Access: usar siempre `now.strftime("%Y-%m-%d %H:%M:%S")` (nunca `datetime.now()` directo, porque `pywin32` lo convierte a UTC `+5h`).
  - Al **leer** desde Access: usar `.replace(tzinfo=None)` (nunca `datetime.fromtimestamp(odt.timestamp())`).
- **Auto-detección en 50+ locales:**
  - `config.json` en el repo **NO** debe tener `database_path` ni `station_id` quemados.
  - `db.py` debe leer `(database_path, station_id)` emparejados desde la misma clave de registro (`_scan_aldelo_registry_profiles`), priorizando BD con `.ldb` activo.
- **Servicio Windows silencioso:** confirmar que `installer.py` lanza el servicio vía `iniciar_servicio_oculto.vbs` (`wscript.exe //B`, `SW_HIDE = 0`) y `start.py` oculta/desconecta consola en `--service` para que ningún cajero pueda cerrar una ventana negra.

## 3. Precuentas, Servicio 10% e Impresoras
- **Servicio 10% (`AutoGratuityPercent` / `GratuityPercent`):** verificar que `create_order` guarda `GratuityPercent` cuando `GeneralSettings.AutoGratuityPercent > 0`, y `get_order_details` + `print_guest_check` desglosan y suman `Servicio`, `Recargo` (`SurchargeAmountUsed`) e `IVA`.
- **Impresora por tablet:** verificar que `print_guest_check` y `print_table_all_checks` respetan `printer_name` por dispositivo sin modificar `StationSettings` de Aldelo.

## 4. APK Offline (`POS T`), Branding y Layout Visual
- **UI 100% local en APK:** confirmar que `android-app/app/build.gradle` sincroniza `../static` a `assets/static` antes de compilar (`syncWebAssets`), y `net-cache.js` solo envía `/api/...` por Wi-Fi (sin cachear `/api/info`).
- **Branding limpio:** confirmar **0 textos visibles o placeholders de `"Aldelo"` o `"PORTONES SONESTA"`** en `static/index.html`, `static/js/app.js` y `MainActivity.java`; logo transparente `truebit_logo.png` sin cuadro blanco y nombre de app **`POS T`**.
- **Auditoría visual obligatoria (cuando se toque CSS/HTML/JS):**
  - Probar en **Horizontal (`1024×768`)** y **Vertical (`768×1024` y `390×844`)** en los 3 tamaños de letra (**Normal 100%**, **Grande 120%**, **Extra Grande 135%**).
  - Verificar `0` desbordamiento horizontal (`scrollWidth <= clientWidth`), `0` errores de consola, `0` imágenes rotas y que ningún elemento flotante tape botones (`Cancelar`, `Listo`, checkboxes).

## 5. Verificación Técnica Pre-Push
1. Ejecutar `python -m py_compile` en todos los archivos `.py` modificados (`start.py`, `installer.py`, `backend/*.py`).
2. Confirmar que el commit dispara y deja en verde (`completed/success`) los workflows en GitHub Actions:
   - `Build Aldelo Android APK` → `POS-T-APK` (`POS-T.apk`)
   - `Build Aldelo Windows Service EXE` → `Aldelo-Windows-Service` (`InstaladorServicioAldelo.exe`)
