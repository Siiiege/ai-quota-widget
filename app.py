"""Frameless floating Windows and macOS desktop widget for Codex, Antigravity, and Zhipu quotas.

Uses a lightweight localhost ThreadingHTTPServer + async native window calls instead of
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
IS_MAC = sys.platform == "darwin"
if IS_MAC:
    APP_DIR = Path.home() / "Library" / "Application Support" / "AI-Quota-Widget"

STATE_PATH = APP_DIR / "state.json"
CACHE_PATH = APP_DIR / "cache.json"
CONFIG_PATH = APP_DIR / "config.json"
UI_PATH = RESOURCE_DIR / "ui" / "index.html"
LOG_PATH = APP_DIR / "widget.log"

WINDOW_TITLE = "AI 额度"
WINDOW_WIDTH = 316
CAPSULE_WIDTH = 396
WINDOW_HEIGHT = 220

DEFAULT_STATE: dict[str, Any] = {
    "x": None,
    "y": None,
    "on_top": True,
    "theme": "dark",
    "refresh_minutes": 5,
    "collapsed": False,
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
SWP_FRAMECHANGED = 0x0020
SWP_ASYNCWINDOWPOS = 0x4000
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
SW_HIDE = 0
SW_SHOW = 5
SW_MINIMIZE = 6
SW_RESTORE = 9
WM_CLOSE = 0x0010

_mutex_handle = None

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
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.DestroyIcon.argtypes = [wintypes.HANDLE]
    user32.DestroyIcon.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    dwmapi.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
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


def restore_failed_groups(data: dict, cache: dict) -> None:
    """Keep the last successful windows and their original timestamp on failure."""
    if not isinstance(cache, dict) or not isinstance(cache.get("providers"), list):
        return
    previous = {p.get("id"): p for p in cache["providers"] if isinstance(p, dict)}
    for item in data["providers"]:
        old = previous.get(item["id"])
        if not item.get("error") or not old or not old.get("groups"):
            continue
        timestamp = old.get("cached_at") if old.get("error") else cache.get("fetched_at")
        if timestamp:
            item.update(groups=old["groups"], cached_at=timestamp)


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


def hide_from_taskbar(hwnd: int) -> None:
    """Hide window from taskbar using WS_EX_TOOLWINDOW without recreating WinForms handle."""
    if os.name != "nt" or not hwnd:
        return
    try:
        ex = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
        new_ex = (ex & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW
        if new_ex != ex:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex)
            user32.SetWindowPos(
                hwnd,
                None,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
            )
    except Exception as exc:
        log_error(f"hide_from_taskbar failed: {exc}")


def apply_window_chrome(hwnd: int, theme: str = "dark") -> None:
    """Apply crisp native Windows 11 rounded corners and theme-matched border without blur artifacts."""
    if os.name != "nt" or not hwnd:
        return
    try:
        corner_pref = ctypes.c_int(2)  # DWMWCP_ROUND
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner_pref), ctypes.sizeof(corner_pref))
        dark_mode = ctypes.c_int(1 if theme != "light" else 0)  # DWMWA_USE_IMMERSIVE_DARK_MODE
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_mode), ctypes.sizeof(dark_mode))
        backdrop_disable = ctypes.c_int(1)  # DWMSBT_DISABLE
        dwmapi.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(backdrop_disable), ctypes.sizeof(backdrop_disable))
    except Exception as exc:
        log_error(f"apply_window_chrome failed: {exc}")


def acquire_single_instance() -> bool:
    global _mutex_handle
    if IS_MAC:
        from mac_window import lock_instance

        _mutex_handle = lock_instance(APP_DIR)
        return _mutex_handle is not None
    if os.name != "nt":
        raise RuntimeError("AI Quota Widget requires Windows or macOS")
    kernel32 = ctypes.windll.kernel32
    _mutex_handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd:
            user32.ShowWindowAsync(hwnd, SW_SHOW)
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
        self.mac = None
        if IS_MAC:
            from mac_window import MacWindow

            self.mac = MacWindow(self)
        self.hwnd: int = 0
        self.drag_origin: tuple[int, int, int, int] | None = None
        self._tray_icon: Any = None
        self._tray_menu: Any = None
        self._tray_ready: bool = False
        self._tray_refs: list[Any] = []

    def set_hwnd(self, hwnd: int) -> None:
        self.hwnd = int(hwnd or 0)

    def save_current_position(self) -> None:
        rect = get_window_rect(self.hwnd)
        if rect is None:
            return
        x, y, width, _ = rect
        if x <= -10000 or y <= -10000:
            return
        # Stored x always refers to the panel, including when closing a wider capsule.
        self.store_position(x + width - round(WINDOW_WIDTH * get_window_scale(self.hwnd)), y)

    def store_position(self, x: int, y: int) -> None:
        with self.state_lock:
            self.state["x"] = x
            self.state["y"] = y
            save_json(STATE_PATH, self.state)

    def toggle_pin(self) -> bool:
        with self.state_lock:
            enabled = not self.state.get("on_top", True)
            self.state["on_top"] = enabled
            save_json(STATE_PATH, self.state)
        self.set_topmost_async(enabled)
        return enabled

    def set_topmost_async(self, on_top: bool) -> None:
        if self.mac:
            self.mac.dispatch(self.mac.set_topmost, on_top)
            return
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
        if self.mac:
            self.mac.dispatch(self.mac.drag_start)
            return
        cursor = get_cursor_pos()
        rect = get_window_rect(self.hwnd)
        if cursor is None or rect is None:
            return
        with self.drag_lock:
            self.drag_origin = (cursor[0], cursor[1], rect[0], rect[1])

    def drag_move(self) -> None:
        if self.mac:
            self.mac.dispatch(self.mac.drag_move)
            return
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
        if self.mac:
            self.mac.dispatch(self.mac.drag_end)
            return
        with self.drag_lock:
            self.drag_origin = None
        self.save_current_position()

    def minimize_async(self) -> None:
        if self.mac:
            self.mac.dispatch(self.mac.hide)
            return
        self.save_current_position()
        if os.name == "nt" and self.hwnd:
            user32.ShowWindowAsync(self.hwnd, SW_HIDE)

    def dispose_tray(self) -> None:
        icon = self._tray_icon
        if icon is not None:
            try:
                icon.Visible = False
                icon.Dispose()
            except Exception as exc:
                log_error(f"dispose_tray failed: {exc}")
            self._tray_icon = None

    def fit_size_async(self, logical_height: int, wide: bool = False) -> None:
        width = CAPSULE_WIDTH if wide else WINDOW_WIDTH
        if self.mac:
            self.mac.dispatch(self.mac.fit_size, max(34, min(720, logical_height)), width)
            return
        if os.name != "nt" or not self.hwnd:
            return
        scale = get_window_scale(self.hwnd)
        phys_w = int(round(width * scale))
        phys_h = int(round(max(34, min(720, int(logical_height))) * scale))
        flags = SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS
        x = y = 0
        rect = get_window_rect(self.hwnd)
        if rect and rect[2] != phys_w and rect[0] > -10000:
            # Keep the expand button anchored when switching widths near the right edge.
            x, y = clamp_position(rect[0] + rect[2] - phys_w, rect[1], phys_w, phys_h)
        else:
            flags |= SWP_NOMOVE
        user32.SetWindowPos(self.hwnd, None, x, y, phys_w, phys_h, flags)

    def close_async(self) -> None:
        if self.mac:
            self.mac.dispatch(self.mac.close)
            return
        self.save_current_position()
        if os.name == "nt" and self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)


def create_tray_icon_image():
    import clr

    clr.AddReference("System.Drawing")
    from System.Drawing import Bitmap, Color, Graphics, Pen, SolidBrush, SystemIcons, Icon
    from System.Drawing.Drawing2D import GraphicsPath, LineCap, SmoothingMode

    try:
        bmp = Bitmap(32, 32)
        g = Graphics.FromImage(bmp)
        g.SmoothingMode = SmoothingMode.AntiAlias
        g.Clear(Color.Transparent)

        # Rounded dark-slate badge
        path = GraphicsPath()
        r = 7
        d = r * 2
        path.AddArc(1, 1, d, d, 180, 90)
        path.AddArc(30 - d, 1, d, d, 270, 90)
        path.AddArc(30 - d, 30 - d, d, d, 0, 90)
        path.AddArc(1, 30 - d, d, d, 90, 90)
        path.CloseFigure()
        bg_brush = SolidBrush(Color.FromArgb(245, 22, 26, 36))
        g.FillPath(bg_brush, path)
        border_pen = Pen(Color.FromArgb(90, 255, 255, 255), 1.0)
        g.DrawPath(border_pen, path)

        # Three clean horizontal quota bars (emerald, sky, indigo)
        bars = [
            (9, 21, Color.FromArgb(255, 16, 185, 129)),
            (16, 25, Color.FromArgb(255, 96, 165, 250)),
            (23, 18, Color.FromArgb(255, 129, 140, 248)),
        ]
        for y, x2, color in bars:
            p = Pen(color, 3.2)
            p.StartCap = LineCap.Round
            p.EndCap = LineCap.Round
            g.DrawLine(p, 7, y, x2, y)
            p.Dispose()

        border_pen.Dispose()
        bg_brush.Dispose()
        path.Dispose()
        g.Dispose()
        hicon = bmp.GetHicon()
        managed_icon = Icon.FromHandle(hicon).Clone()
        if os.name == "nt":
            try:
                user32.DestroyIcon(int(hicon.ToInt64()))
            except Exception:
                pass
        bmp.Dispose()
        return managed_icon
    except Exception as exc:
        log_error(f"create_tray_icon_image fallback: {exc}")
        return SystemIcons.Application


def setup_tray_icon(form: Any, ctx: AppContext) -> None:
    if os.name != "nt" or form is None or ctx._tray_ready:
        return
    try:
        import clr

        clr.AddReference("System.Windows.Forms")
        import System.Windows.Forms as WinForms

        if form.InvokeRequired:
            log_error("setup_tray_icon skipped: called off WinForms STA UI thread")
            return

        def toggle_visibility() -> None:
            try:
                if not ctx.hwnd:
                    return
                is_vis = bool(user32.IsWindowVisible(ctx.hwnd))
                if is_vis:
                    ctx.save_current_position()
                    user32.ShowWindowAsync(ctx.hwnd, SW_HIDE)
                else:
                    user32.ShowWindowAsync(ctx.hwnd, SW_SHOW)
                    with ctx.state_lock:
                        cur_theme = str(ctx.state.get("theme", "dark"))
                        cur_top = bool(ctx.state.get("on_top", True))
                    apply_window_chrome(ctx.hwnd, cur_theme)
                    ctx.set_topmost_async(cur_top)
                    user32.SetForegroundWindow(ctx.hwnd)
            except Exception as exc:
                log_error(f"toggle_visibility failed: {exc}")

        menu = WinForms.ContextMenuStrip()
        item_toggle = WinForms.ToolStripMenuItem("显示 / 隐藏卡片")
        item_pin = WinForms.ToolStripMenuItem("窗口置顶")
        item_pin.CheckOnClick = False
        sep = WinForms.ToolStripSeparator()
        item_quit = WinForms.ToolStripMenuItem("退出")

        def on_menu_opening(_sender, _e) -> None:
            with ctx.state_lock:
                item_pin.Checked = bool(ctx.state.get("on_top", True))

        def on_toggle_click(_sender, _e) -> None:
            toggle_visibility()

        def on_pin_click(_sender, _e) -> None:
            item_pin.Checked = ctx.toggle_pin()

        def on_quit_click(_sender, _e) -> None:
            ctx.save_current_position()
            ctx.dispose_tray()
            if ctx.hwnd:
                user32.PostMessageW(ctx.hwnd, WM_CLOSE, 0, 0)
            else:
                form.Close()

        def on_tray_mouse_click(_sender, e) -> None:
            if e.Button == WinForms.MouseButtons.Left:
                toggle_visibility()

        menu.Opening += on_menu_opening
        item_toggle.Click += on_toggle_click
        item_pin.Click += on_pin_click
        item_quit.Click += on_quit_click

        menu.Items.Add(item_toggle)
        menu.Items.Add(item_pin)
        menu.Items.Add(sep)
        menu.Items.Add(item_quit)

        notify = WinForms.NotifyIcon()
        notify.Icon = create_tray_icon_image()
        notify.Text = "AI 额度（点击显示/隐藏）"
        notify.ContextMenuStrip = menu
        notify.MouseClick += on_tray_mouse_click
        notify.Visible = True

        ctx._tray_icon = notify
        ctx._tray_menu = menu
        ctx._tray_refs.extend(
            [item_toggle, item_pin, sep, item_quit, on_menu_opening, on_toggle_click, on_pin_click, on_quit_click, on_tray_mouse_click]
        )
        ctx._tray_ready = bool(notify.Visible)
    except Exception as exc:
        log_error(f"setup_tray_icon failed: {exc}")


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
                enabled = ctx.config.get("providers")
                if not isinstance(enabled, list):
                    enabled = list(providers.SUPPORTED_PROVIDERS)
                self._send_json(200, {
                    "state": st,
                    "cache": cache,
                    "settings": {
                        "providers": enabled,
                        "refresh_minutes": st.get("refresh_minutes", 5),
                    },
                    "tray_ready": bool(ctx._tray_ready),
                    "platform": sys.platform,
                })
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
                    restore_failed_groups(data, load_json(CACHE_PATH, {}))
                    save_json(CACHE_PATH, data)
                    self._send_json(200, data)
                except Exception as exc:
                    log_error(f"refresh failed: {exc}")
                    self._send_json(500, {"error": str(exc)})
                finally:
                    ctx.refresh_lock.release()
                return

            if path == "/api/settings":
                try:
                    payload = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
                    if not isinstance(payload, dict):
                        self._send_json(400, {"error": "设置内容格式无效"})
                        return
                    selected = payload.get("providers")
                    interval = payload.get("refresh_minutes")
                    if not isinstance(selected, list):
                        raise ValueError("providers must be a list")
                    selected = list(dict.fromkeys(
                        str(item).strip().lower()
                        for item in selected
                        if str(item).strip().lower() in providers.SUPPORTED_PROVIDERS
                    ))
                    if not selected:
                        self._send_json(400, {"error": "至少启用一个服务"})
                        return
                    if isinstance(interval, bool) or not isinstance(interval, int) or not 1 <= interval <= 60:
                        self._send_json(400, {"error": "刷新间隔需为 1 到 60 分钟"})
                        return

                    updated_config = dict(ctx.config)
                    updated_config["providers"] = selected
                    updated_config["refresh_minutes"] = interval
                    tmp_path = CONFIG_PATH.with_suffix(".tmp")
                    tmp_path.write_text(json.dumps(updated_config, ensure_ascii=False, indent=2), encoding="utf-8")
                    tmp_path.replace(CONFIG_PATH)
                    ctx.config = updated_config
                    with ctx.state_lock:
                        ctx.state["refresh_minutes"] = interval
                        save_json(STATE_PATH, ctx.state)
                    self._send_json(200, {"providers": selected, "refresh_minutes": interval})
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(400, {"error": str(exc)})
                except Exception as exc:
                    log_error(f"save settings failed: {exc}")
                    self._send_json(500, {"error": "设置保存失败，请检查目录写入权限"})
                return

            if path == "/api/pin":
                new_val = ctx.toggle_pin()
                self._send_json(200, {"on_top": new_val})
                return

            if path == "/api/collapse":
                try:
                    payload = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
                except Exception:
                    payload = {}
                with ctx.state_lock:
                    if isinstance(payload, dict) and isinstance(payload.get("collapsed"), bool):
                        new_val = payload["collapsed"]
                    else:
                        new_val = not bool(ctx.state.get("collapsed", False))
                    ctx.state["collapsed"] = new_val
                    save_json(STATE_PATH, ctx.state)
                self._send_json(200, {"collapsed": new_val})
                return

            if path == "/api/theme":
                with ctx.state_lock:
                    cur = ctx.state.get("theme", "dark")
                    new_val = "light" if cur == "dark" else "dark"
                    ctx.state["theme"] = new_val
                    save_json(STATE_PATH, ctx.state)
                apply_window_chrome(ctx.hwnd, new_val)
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
                    ctx.fit_size_async(height, payload.get("wide") is True)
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
    if IS_MAC:
        APP_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not acquire_single_instance():
        return

    config = providers.load_config(CONFIG_PATH)
    loaded = load_json(STATE_PATH, {})
    state = dict(DEFAULT_STATE)
    if isinstance(loaded, dict):
        state.update(loaded)
    if isinstance(config.get("refresh_minutes"), (int, float)) and config["refresh_minutes"] >= 1:
        state["refresh_minutes"] = int(config["refresh_minutes"])

    ctx = AppContext(state, config)
    server, port = start_local_server(ctx)
    bg_color = "#F3F5F9" if state.get("theme") == "light" else "#101218"

    window = webview.create_window(
        title=WINDOW_TITLE,
        url=f"http://127.0.0.1:{port}/",
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        min_size=(260, 32),
        frameless=True,
        easy_drag=False,
        resizable=False,
        transparent=False,
        shadow=True,
        on_top=bool(state.get("on_top", True)),
        background_color=bg_color,
    )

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
        if ctx.mac:
            ctx.mac.attach(window)
            return
        hwnd = _resolve_hwnd()
        if hwnd:
            ctx.set_hwnd(hwnd)
            hide_from_taskbar(hwnd)
            with ctx.state_lock:
                cur_theme = str(ctx.state.get("theme", "dark"))
            apply_window_chrome(hwnd, cur_theme)
        if window.native is not None:
            setup_tray_icon(window.native, ctx)

    def on_shown() -> None:
        # Runs on pywebview's background worker thread: only thread-safe Win32 calls here
        hwnd = _resolve_hwnd()
        ctx.set_hwnd(hwnd)
        if hwnd:
            hide_from_taskbar(hwnd)
            with ctx.state_lock:
                cur_theme = str(ctx.state.get("theme", "dark"))
            apply_window_chrome(hwnd, cur_theme)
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
        if ctx.mac:
            ctx.mac.save_position()
            return
        ctx.save_current_position()
        ctx.dispose_tray()

    window.events.before_show += on_before_show
    if not IS_MAC:
        window.events.shown += on_shown
    window.events.closing += on_closing

    try:
        webview.start(gui="cocoa" if IS_MAC else "edgechromium", debug=False)
    finally:
        if ctx.mac:
            ctx.mac.dispose()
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
