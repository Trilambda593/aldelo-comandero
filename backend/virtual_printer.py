import os
import json
import uuid
import socket
import threading
from datetime import datetime
from typing import List, Dict, Any, Tuple
from PIL import Image, ImageDraw, ImageFont

from backend.paths import get_app_dir

VIRTUAL_PRINTER_NAME = "IMPRESORA VIRTUAL (Vista Previa)"
WINDOWS_VIRTUAL_PRINTER_NAME = "ALDELO VIRTUAL 80MM"
MAX_STORED_PRINTS = 60
_tcp_server_started = False
_index_lock = threading.RLock()


def get_virtual_prints_dir() -> str:
    d = os.path.join(get_app_dir(), "virtual_prints")
    os.makedirs(d, exist_ok=True)
    return d


def _get_index_path() -> str:
    return os.path.join(get_virtual_prints_dir(), "index.json")


def _load_index() -> List[Dict[str, Any]]:
    with _index_lock:
        idx_path = _get_index_path()
        if os.path.exists(idx_path):
            try:
                with open(idx_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        return data
            except Exception:
                pass
        return []


def _save_index(items: List[Dict[str, Any]]):
    with _index_lock:
        idx_path = _get_index_path()
        tmp_path = idx_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, idx_path)


def _load_mono_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    win_fonts = r"C:\Windows\Fonts"
    candidates = (
        ["consolab.ttf", "courbd.ttf", "lucon.ttf", "arialbd.ttf"]
        if bold
        else ["consola.ttf", "cour.ttf", "lucon.ttf", "arial.ttf"]
    )
    for fname in candidates:
        fpath = os.path.join(win_fonts, fname)
        if os.path.exists(fpath):
            try:
                return ImageFont.truetype(fpath, size)
            except Exception:
                pass
    return ImageFont.load_default()


def parse_escpos_lines(raw_data: bytes) -> List[Dict[str, Any]]:
    """
    Parses raw ESC/POS byte stream into styled visual lines preserving
    alignment (left/center/right), bold, double-width, and double-height.
    """
    lines: List[Dict[str, Any]] = []
    buf = bytearray()

    align = 0  # 0=left, 1=center, 2=right
    bold = False
    scale_x = 1
    scale_y = 1

    def flush_line():
        nonlocal buf
        text = buf.decode("cp850", errors="replace").replace("\r", "")
        lines.append({
            "text": text,
            "align": align,
            "bold": bold,
            "scale_x": scale_x,
            "scale_y": scale_y,
        })
        buf = bytearray()

    i = 0
    n = len(raw_data)
    while i < n:
        b = raw_data[i]

        # ESC (0x1B) commands
        if b == 0x1B and i + 1 < n:
            cmd = raw_data[i + 1]
            if cmd == 0x40:  # ESC @ Reset
                align = 0
                bold = False
                scale_x = 1
                scale_y = 1
                i += 2
                continue
            elif cmd == 0x61 and i + 2 < n:  # ESC a n (Align)
                align = raw_data[i + 2] & 0x03
                i += 3
                continue
            elif cmd == 0x45 and i + 2 < n:  # ESC E n (Bold)
                bold = (raw_data[i + 2] != 0)
                i += 3
                continue
            elif cmd == 0x21 and i + 2 < n:  # ESC ! n (Print mode)
                mode = raw_data[i + 2]
                bold = bool(mode & 0x08)
                scale_y = 2 if (mode & 0x10) else 1
                scale_x = 2 if (mode & 0x20) else 1
                i += 3
                continue
            elif cmd == 0x64 and i + 2 < n:  # ESC d n (Feed n lines)
                if buf:
                    flush_line()
                feed = min(raw_data[i + 2], 8)
                for _ in range(feed):
                    lines.append({"text": "", "align": 0, "bold": False, "scale_x": 1, "scale_y": 1})
                i += 3
                continue
            elif cmd == 0x74 and i + 2 < n:  # ESC t n (Code table)
                i += 3
                continue
            elif cmd == 0x70 and i + 4 < n:  # ESC p m t1 t2 (Cash drawer pulse)
                i += 5
                continue
            else:
                i += 2
                continue

        # GS (0x1D) commands
        if b == 0x1D and i + 1 < n:
            cmd = raw_data[i + 1]
            if cmd == 0x21 and i + 2 < n:  # GS ! n (Character size)
                val = raw_data[i + 2]
                scale_y = min(3, (val & 0x07) + 1)
                scale_x = min(3, ((val >> 4) & 0x07) + 1)
                i += 3
                continue
            elif cmd == 0x56:  # GS V (Paper cut)
                if buf:
                    flush_line()
                # Skip mode byte (+ optional feed byte for mode 65/66)
                if i + 2 < n and raw_data[i + 2] in (65, 66) and i + 3 < n:
                    i += 4
                elif i + 2 < n:
                    i += 3
                else:
                    i += 2
                continue
            else:
                i += 2
                continue

        if b == 0x0A:  # LF
            flush_line()
            i += 1
            continue
        elif b == 0x0D:  # CR
            i += 1
            continue

        buf.append(b)
        i += 1

    if buf:
        flush_line()

    # Trim excessive trailing blank lines (leave at most 2)
    while len(lines) > 2 and lines[-1]["text"] == "" and lines[-2]["text"] == "":
        lines.pop()

    return lines


def render_escpos_to_png(
    raw_data: bytes,
    printer_name: str = VIRTUAL_PRINTER_NAME,
    job_title: str = "Ticket Aldelo"
) -> Dict[str, Any]:
    """
    Renders raw ESC/POS bytes into a realistic 80mm thermal receipt PNG image
    and stores it in virtual_prints/.
    """
    lines = parse_escpos_lines(raw_data)

    paper_w = 576  # Standard 80mm thermal printer width (203 DPI)
    pad_x = 28
    pad_top = 34
    pad_bottom = 40
    usable_w = paper_w - (pad_x * 2)

    base_font_size = 21  # ~40-42 chars across 520px in Consolas
    font_reg = _load_mono_font(base_font_size, bold=False)
    font_bold = _load_mono_font(base_font_size, bold=True)
    base_line_h = 28

    # First pass: compute total height
    total_h = pad_top + pad_bottom
    for ln in lines:
        total_h += base_line_h * ln["scale_y"]

    total_h = max(total_h, 240)

    # Create thermal paper canvas (warm off-white thermal paper)
    img = Image.new("RGB", (paper_w, total_h), (252, 252, 250))
    draw = ImageDraw.Draw(img)

    # Subtle serrated top/bottom tear edge
    tooth = 12
    for x in range(0, paper_w, tooth):
        draw.polygon([(x, 0), (x + tooth // 2, 7), (x + tooth, 0)], fill=(230, 232, 236))
        draw.polygon([(x, total_h), (x + tooth // 2, total_h - 7), (x + tooth, total_h)], fill=(230, 232, 236))

    y = pad_top
    for ln in lines:
        text = ln["text"]
        sx = ln["scale_x"]
        sy = ln["scale_y"]
        line_h = base_line_h * sy
        fnt = font_bold if ln["bold"] else font_reg

        if text:
            # Render line onto a small temp image so we can accurately stretch 2x width / 2x height like ESC/POS
            bbox = draw.textbbox((0, 0), text, font=fnt)
            tw = max(1, bbox[2] - bbox[0])
            th = max(base_line_h, bbox[3] - bbox[1] + 6)

            tmp = Image.new("RGBA", (tw + 4, th), (0, 0, 0, 0))
            tmp_draw = ImageDraw.Draw(tmp)
            tmp_draw.text((0, 0), text, font=fnt, fill=(18, 18, 22, 255))

            if sx > 1 or sy > 1:
                new_w = tw * sx
                new_h = th * sy
                if new_w > usable_w:
                    new_w = usable_w
                tmp = tmp.resize((max(1, new_w), max(1, new_h)), Image.Resampling.LANCZOS)

            draw_w = tmp.width
            if ln["align"] == 1:  # Center
                x = pad_x + max(0, (usable_w - draw_w) // 2)
            elif ln["align"] == 2:  # Right
                x = pad_x + max(0, usable_w - draw_w)
            else:  # Left
                x = pad_x

            img.paste(tmp, (x, y), tmp)

        y += line_h

    # Save PNG
    now = datetime.now()
    uid = uuid.uuid4().hex[:8]
    filename = f"ticket_{now.strftime('%Y%m%d_%H%M%S')}_{uid}.png"
    out_path = os.path.join(get_virtual_prints_dir(), filename)
    img.save(out_path, format="PNG")

    entry = {
        "id": uid,
        "filename": filename,
        "image_url": f"/api/virtual-prints/image/{filename}",
        "printer_name": printer_name,
        "job_title": job_title,
        "created_at": now.strftime("%d/%m/%Y %I:%M:%S %p"),
        "lines_count": len(lines)
    }

    with _index_lock:
        items = _load_index()
        items.insert(0, entry)

        # Prune old files beyond MAX_STORED_PRINTS
        if len(items) > MAX_STORED_PRINTS:
            for old in items[MAX_STORED_PRINTS:]:
                old_path = os.path.join(get_virtual_prints_dir(), old.get("filename", ""))
                if os.path.exists(old_path):
                    try:
                        os.remove(old_path)
                    except Exception:
                        pass
            items = items[:MAX_STORED_PRINTS]

        _save_index(items)
    return entry


def list_virtual_prints() -> List[Dict[str, Any]]:
    vdir = get_virtual_prints_dir()
    with _index_lock:
        items = _load_index()
        valid = [it for it in items if os.path.exists(os.path.join(vdir, it.get("filename", "")))]
        if len(valid) != len(items):
            _save_index(valid)
        return valid


def clear_virtual_prints() -> int:
    vdir = get_virtual_prints_dir()
    with _index_lock:
        items = _load_index()
        removed = 0
        for it in items:
            fpath = os.path.join(vdir, it.get("filename", ""))
            if os.path.exists(fpath):
                try:
                    os.remove(fpath)
                    removed += 1
                except Exception:
                    pass
        _save_index([])
        return removed


def start_virtual_printer_tcp_server(host: str = "127.0.0.1", port: int = 9100):
    """
    Starts a lightweight RAW TCP/9100 server so a real Windows Printer
    ('ALDELO VIRTUAL 80MM' using 'Generic / Text Only' -> 127.0.0.1:9100)
    can receive print jobs directly from Aldelo POS original (AFR38.exe)
    and render them live as 80mm thermal PNG images.
    """
    global _tcp_server_started
    if _tcp_server_started:
        return
    _tcp_server_started = True

    def _handle_client(conn: socket.socket, addr):
        chunks = []
        try:
            conn.settimeout(2.0)
            while True:
                data = conn.recv(4096)
                if not data:
                    break
                chunks.append(data)
        except socket.timeout:
            pass
        except Exception as e:
            print(f"[VirtualPrinter 9100] Client read error: {e}")
        finally:
            try:
                conn.close()
            except Exception:
                pass

        raw = b"".join(chunks)
        if raw.strip():
            try:
                entry = render_escpos_to_png(
                    raw,
                    printer_name=WINDOWS_VIRTUAL_PRINTER_NAME,
                    job_title="Impresión desde Aldelo POS"
                )
                print(f"[VirtualPrinter 9100] Captured job -> {entry['filename']} ({len(raw)} bytes)")
            except Exception as e:
                print(f"[VirtualPrinter 9100] Render error: {e}")

    def _server_loop():
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind((host, port))
            srv.listen(10)
            print(f"[VirtualPrinter 9100] Listening on {host}:{port} for '{WINDOWS_VIRTUAL_PRINTER_NAME}'")
        except Exception as e:
            print(f"[VirtualPrinter 9100] Could not bind {host}:{port}: {e}")
            return

        while True:
            try:
                client_conn, addr = srv.accept()
                threading.Thread(target=_handle_client, args=(client_conn, addr), daemon=True).start()
            except Exception as e:
                print(f"[VirtualPrinter 9100] Accept error: {e}")
                break

    threading.Thread(target=_server_loop, daemon=True).start()

