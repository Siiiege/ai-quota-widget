"""Frameless floating Windows desktop widget for Codex, Antigravity, and Zhipu quotas.

Uses a lightweight localhost ThreadingHTTPServer + async Win32 window calls instead of
pywebview's js_api/evaluate_js bridge to completely avoid WinForms STA deadlocks.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import http.server
import json
import os
import sys
import threading
import traceback
from pathlib import Path
from typing import Any

import webview

import providers

FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))

STATE_PATH = APP_DIR / "state.json"
CACHE_PATH = APP_DIR / "cache.json"
CONFIG_PATH = APP_DIR / "config.json"
UI_PATH = RESOURCE_DIR / "ui" / "index.html"
LOG_PATH = APP_DIR / "widget.log"

WINDOW_TITLE = "AI 额度"
WINDOW_WIDTH = 344
WINDOW_HEIGHT = 480

DEFAULT_STATE: dict[str, Any] = {
    "x": None,
    "y": None,
    "on_top": True,
    "theme": "dark",
    "refresh_minutes": 5,
}

MUTEX_NAME = "Global\\AIQuotaWidget_SingleInstance_v1"
ERROR_ALREADY_EXISTS = 183

# Win32 constants
HWND_TOPMOST = ctypes.c_void_p(-1)
HWND_NOTOPMOST = ctypes.c_void_p(-2)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_ASYNCWINDOWPOS = 0x4000
SW_MINIMIZE = 6
SW_RESTORE = 9
WM_CLOSE = 0x0010

_mutex_handle = None


class MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


if os.name == "nt":
    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindowAsync.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    dwmapi.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    dwmapi.DwmExtendFrameIntoClientArea.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(MARGINS),
    ]


def log_error(message: str) -> None:
    try:
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(message.rstrip() + "\n")
    except Exception:
        pass


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data: Any) -> None:
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:
        log_error(f"save_json({path.name}) failed: {exc}")


def get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if os.name != "nt" or not hwnd:
        return None
    rect = wintypes.RECT()
    if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
    return None


def get_window_scale(hwnd: int) -> float:
    if os.name != "nt" or not hwnd:
        return 1.0
    try:
        dpi = user32.GetDpiForWindow(hwnd)
        if dpi and dpi > 0:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def get_cursor_pos() -> tuple[int, int] | None:
    if os.name != "nt":
        return None
    pt = wintypes.POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        return (pt.x, pt.y)
    return None


def clamp_position(x: int | None, y: int | None, phys_w: int, phys_h: int) -> tuple[int, int]:
    if os.name != "nt":
        return (x or 100, y or 60)
    vx = user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
    vy = user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
    vw = user32.GetSystemMetrics(78)  # SM_CXVIRTUALSCREEN
    vh = user32.GetSystemMetrics(79)  # SM_CYVIRTUALSCREEN
    primary_w = user32.GetSystemMetrics(0)
    if x is None or y is None:
        return (max(0, primary_w - phys_w - 24), 48)
    clamped_x = max(vx, min(int(x), vx + vw - phys_w))
    clamped_y = max(vy, min(int(y), vy + vh - min(phys_h, 120)))
    return (clamped_x, clamped_y)


def extend_frame_glass(hwnd: int) -> None:
    if os.name != "nt" or not hwnd:
        return
    try:
        margins = MARGINS(-1, -1, -1, -1)
        dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
    except Exception as exc:
        log_error(f"extend_frame_glass failed: {exc}")


def apply_glass_backdrop(hwnd: int, theme: str = "dark") -> None:
    if os.name != "nt" or not hwnd:
        return
    try:
        extend_frame_glass(hwnd)
        corner_pref = ctypes.c_int(2)  # DWMWCP_ROUND
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner_pref), ctypes.sizeof(corner_pref))
        dark_mode = ctypes.c_int(1 if theme != "light" else 0)  # DWMWA_USE_IMMERSIVE_DARK_MODE
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_mode), ctypes.sizeof(dark_mode))
        backdrop = ctypes.c_int(3)  # DWMSBT_TRANSIENTWINDOW (Acrylic)
        dwmapi.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(backdrop), ctypes.sizeof(backdrop))
    except Exception as exc:
        log_error(f"apply_glass_backdrop failed: {exc}")


def acquire_single_instance() -> bool:
    global _mutex_handle
    if os.name != "nt":
        return True
    kernel32 = ctypes.windll.kernel32
    _mutex_handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd:
            user32.ShowWindowAsync(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
        return False
    return True


class AppContext:
    def __init__(self, state: dict[str, Any], config: dict[str, Any]) -> None:
        self.state = state
        self.config = config
        self.state_lock = threading.Lock()
        self.refresh_lock = threading.Lock()
        self.drag_lock = threading.Lock()
        self.hwnd: int = 0
        self.drag_origin: tuple[int, int, int, int] | None = None

    def set_hwnd(self, hwnd: int) -> None:
        self.hwnd = int(hwnd or 0)

    def save_current_position(self) -> None:
        rect = get_window_rect(self.hwnd)
        if rect is None:
            return
        x, y, _, _ = rect
        if x <= -10000 or y <= -10000:
            return
        with self.state_lock:
            self.state["x"] = x
            self.state["y"] = y
            save_json(STATE_PATH, self.state)

    def set_topmost_async(self, on_top: bool) -> None:
        if os.name != "nt" or not self.hwnd:
            return
        insert_after = HWND_TOPMOST if on_top else HWND_NOTOPMOST
        user32.SetWindowPos(
            self.hwnd,
            insert_after,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS,
        )

    def drag_start(self) -> None:
        cursor = get_cursor_pos()
        rect = get_window_rect(self.hwnd)
        if cursor is None or rect is None:
            return
        with self.drag_lock:
            self.drag_origin = (cursor[0], cursor[1], rect[0], rect[1])

    def drag_move(self) -> None:
        if os.name != "nt" or not self.hwnd:
            return
        cursor = get_cursor_pos()
        if cursor is None:
            return
        with self.drag_lock:
            origin = self.drag_origin
        if origin is None:
            return
        sx, sy, wx, wy = origin
        nx = wx + (cursor[0] - sx)
        ny = wy + (cursor[1] - sy)
        user32.SetWindowPos(
            self.hwnd,
            None,
            nx,
            ny,
            0,
            0,
            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS,
        )

    def drag_end(self) -> None:
        with self.drag_lock:
            self.drag_origin = None
        self.save_current_position()

    def minimize_async(self) -> None:
        if os.name == "nt" and self.hwnd:
            user32.ShowWindowAsync(self.hwnd, SW_MINIMIZE)

    def fit_size_async(self, logical_height: int) -> None:
        if os.name != "nt" or not self.hwnd:
            return
        scale = get_window_scale(self.hwnd)
        phys_w = int(round(WINDOW_WIDTH * scale))
        phys_h = int(round(max(180, min(720, int(logical_height))) * scale))
        user32.SetWindowPos(
            self.hwnd,
            None,
            0,
            0,
            phys_w,
            phys_h,
            SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS,
        )

    def close_async(self) -> None:
        self.save_current_position()
        if os.name == "nt" and self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)


def make_handler(ctx: AppContext):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        def _send_json(self, status: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8")

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/" or path == "/index.html":
                html = UI_PATH.read_bytes()
                self._send_bytes(200, html, "text/html; charset=utf-8")
                return
            if path == "/api/init":
                with ctx.state_lock:
                    st = dict(ctx.state)
                cache = load_json(CACHE_PATH, None)
                self._send_json(200, {"state": st, "cache": cache})
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            length = int(self.headers.get("Content-Length") or "0")
            body_bytes = b""
            if length > 0:
                try:
                    body_bytes = self.rfile.read(length)
                except OSError:
                    body_bytes = b""

            if path == "/api/refresh":
                if not ctx.refresh_lock.acquire(blocking=False):
                    self._send_json(200, {"busy": True})
                    return
                try:
                    data = providers.fetch_all(ctx.config)
                    save_json(CACHE_PATH, data)
                    self._send_json(200, data)
                except Exception as exc:
                    log_error(f"refresh failed: {exc}")
                    self._send_json(500, {"error": str(exc)})
                finally:
                    ctx.refresh_lock.release()
                return

            if path == "/api/pin":
                with ctx.state_lock:
                    new_val = not bool(ctx.state.get("on_top", True))
                    ctx.state["on_top"] = new_val
                    save_json(STATE_PATH, ctx.state)
                ctx.set_topmost_async(new_val)
                self._send_json(200, {"on_top": new_val})
                return

            if path == "/api/theme":
                with ctx.state_lock:
                    cur = ctx.state.get("theme", "dark")
                    new_val = "light" if cur == "dark" else "dark"
                    ctx.state["theme"] = new_val
                    save_json(STATE_PATH, ctx.state)
                apply_glass_backdrop(ctx.hwnd, new_val)
                self._send_json(200, {"theme": new_val})
                return

            if path == "/api/drag/start":
                ctx.drag_start()
                self._send_json(200, {"ok": True})
                return

            if path == "/api/drag/move":
                ctx.drag_move()
                self._send_json(200, {"ok": True})
                return

            if path == "/api/drag/end":
                ctx.drag_end()
                self._send_json(200, {"ok": True})
                return

            if path == "/api/fit":
                try:
                    payload = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
                    height = int(payload.get("height", WINDOW_HEIGHT))
                    ctx.fit_size_async(height)
                    self._send_json(200, {"ok": True})
                except Exception:
                    self._send_json(400, {"ok": False})
                return

            if path == "/api/minimize":
                ctx.minimize_async()
                self._send_json(200, {"ok": True})
                return

            if path == "/api/close":
                self._send_json(200, {"ok": True})
                ctx.close_async()
                return

            self._send_json(404, {"error": "not_found"})

    return Handler


def start_local_server(ctx: AppContext) -> tuple[http.server.ThreadingHTTPServer, int]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(ctx))
    server.daemon_threads = True
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def main() -> None:
    if not acquire_single_instance():
        return

    config = providers.load_config(CONFIG_PATH)
    loaded = load_json(STATE_PATH, {})
    state = dict(DEFAULT_STATE)
    if isinstance(config.get("refresh_minutes"), (int, float)) and config["refresh_minutes"] >= 1:
        state["refresh_minutes"] = int(config["refresh_minutes"])
    if isinstance(loaded, dict):
        state.update(loaded)

    ctx = AppContext(state, config)
    server, port = start_local_server(ctx)
    bg_color = "#F4F6FB" if state.get("theme") == "light" else "#0D1018"

    window = webview.create_window(
        title=WINDOW_TITLE,
        url=f"http://127.0.0.1:{port}/",
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        frameless=True,
        easy_drag=False,
        resizable=False,
        transparent=True,
        on_top=bool(state.get("on_top", True)),
        background_color=bg_color,
    )

    def _set_glass_backcolor() -> None:
        try:
            if window.native is not None:
                from System.Drawing import Color

                window.native.BackColor = Color.FromArgb(0, 0, 0)
        except Exception as exc:
            log_error(f"set_glass_backcolor failed: {exc}")

    def _resolve_hwnd() -> int:
        hwnd = 0
        try:
            if window.native is not None:
                hwnd = int(window.native.Handle.ToInt32())
        except Exception:
            hwnd = 0
        if not hwnd and os.name == "nt":
            hwnd = int(user32.FindWindowW(None, WINDOW_TITLE) or 0)
        return hwnd

    def on_before_show() -> None:
        _set_glass_backcolor()
        hwnd = _resolve_hwnd()
        if hwnd:
            ctx.set_hwnd(hwnd)
            with ctx.state_lock:
                cur_theme = str(ctx.state.get("theme", "dark"))
            apply_glass_backdrop(hwnd, cur_theme)

    def on_shown() -> None:
        _set_glass_backcolor()
        hwnd = _resolve_hwnd()
        ctx.set_hwnd(hwnd)
        if hwnd:
            with ctx.state_lock:
                cur_theme = str(ctx.state.get("theme", "dark"))
            apply_glass_backdrop(hwnd, cur_theme)
            scale = get_window_scale(hwnd)
            phys_w = int(round(WINDOW_WIDTH * scale))
            phys_h = int(round(WINDOW_HEIGHT * scale))
            x, y = clamp_position(state.get("x"), state.get("y"), phys_w, phys_h)
            user32.SetWindowPos(
                hwnd,
                None,
                x,
                y,
                phys_w,
                phys_h,
                SWP_NOZORDER | SWP_NOACTIVATE,
            )

    def on_closing() -> None:
        ctx.save_current_position()

    window.events.before_show += on_before_show
    window.events.shown += on_shown
    window.events.closing += on_closing

    try:
        webview.start(gui="edgechromium", debug=False)
    finally:
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log_error(traceback.format_exc())
        sys.exit(1)
