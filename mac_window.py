"""Cocoa integration. All NSWindow operations run on the main thread."""

from __future__ import annotations

import fcntl
from pathlib import Path

import AppKit as ak
from PyObjCTools import AppHelper


def lock_instance(directory: Path):
    lock = (directory / "widget.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return None
    return lock


class MenuTarget(ak.NSObject):
    def toggleWindow_(self, sender):
        window = self.owner.native
        if window.isVisible():
            self.owner.hide()
        else:
            ak.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            window.makeKeyAndOrderFront_(None)

    def togglePin_(self, sender):
        self.owner.context.toggle_pin()

    def quitWidget_(self, sender):
        self.owner.close()


class MacWindow:
    def __init__(self, context):
        self.context = context
        self.native = None
        self.drag = None
        self.status = None
        self.target = None
        self.pin = None

    def attach(self, window):
        self.native = window.native
        self.panel_width = self.native.frame().size.width
        self.native.setMovableByWindowBackground_(False)
        self.restore_position()
        self.target = MenuTarget.alloc().init()
        self.target.owner = self
        menu = ak.NSMenu.alloc().initWithTitle_("AI 额度")
        for title, action in (("显示 / 隐藏卡片", "toggleWindow:"),
                              ("窗口置顶", "togglePin:"), ("退出", "quitWidget:")):
            item = menu.addItemWithTitle_action_keyEquivalent_(title, action, "")
            item.setTarget_(self.target)
            if action == "togglePin:":
                self.pin = item
        self.status = ak.NSStatusBar.systemStatusBar().statusItemWithLength_(ak.NSVariableStatusItemLength)
        self.status.button().setTitle_("AI 额度")
        self.status.setMenu_(menu)
        self.set_topmost(self.context.state["on_top"])
        self.context._tray_ready = True
        ak.NSApplication.sharedApplication().setActivationPolicy_(ak.NSApplicationActivationPolicyAccessory)

    def restore_position(self):
        frame = self.native.frame()
        state = self.context.state
        x, top = state.get("x"), state.get("y")
        if isinstance(x, (int, float)) and isinstance(top, (int, float)):
            x += self.panel_width - frame.size.width
            for screen in ak.NSScreen.screens():
                if ak.NSPointInRect((x + frame.size.width / 2, top - 16), screen.visibleFrame()):
                    self.native.setFrameTopLeftPoint_((x, top))
                    return
        area = ak.NSScreen.mainScreen().visibleFrame()
        self.native.setFrameTopLeftPoint_((ak.NSMaxX(area) - frame.size.width - 24, ak.NSMaxY(area) - 24))

    def save_position(self):
        frame = self.native.frame()
        self.context.store_position(round(ak.NSMaxX(frame) - self.panel_width), round(ak.NSMaxY(frame)))

    def set_topmost(self, enabled):
        self.native.setLevel_(ak.NSFloatingWindowLevel if enabled else ak.NSNormalWindowLevel)
        if self.pin is not None:
            self.pin.setState_(int(enabled))

    def fit_size(self, height, width=None):
        frame = self.native.frame()
        top = ak.NSMaxY(frame)
        screen = self.native.screen() or ak.NSScreen.mainScreen()
        area = screen.visibleFrame()
        if width is not None and frame.size.width != width:
            right = min(ak.NSMaxX(frame), ak.NSMaxX(area))
            frame.origin.x = max(area.origin.x, right - width)
            frame.size.width = width
        frame.size.height = height
        frame.origin.y = max(area.origin.y, min(top, ak.NSMaxY(area)) - height)
        self.native.setFrame_display_(frame, True)

    def drag_start(self):
        mouse = ak.NSEvent.mouseLocation()
        origin = self.native.frame().origin
        self.drag = (origin.x - mouse.x, origin.y - mouse.y)

    def drag_move(self):
        if self.drag is not None:
            mouse = ak.NSEvent.mouseLocation()
            self.native.setFrameOrigin_((mouse.x + self.drag[0], mouse.y + self.drag[1]))

    def drag_end(self):
        self.drag_move()
        self.drag = None
        self.save_position()

    def hide(self):
        self.save_position()
        if self.status is not None:
            self.native.orderOut_(None)
        else:
            self.native.miniaturize_(None)

    def close(self):
        self.save_position()
        self.native.close()

    def dispose(self):
        if self.status is not None:
            ak.NSStatusBar.systemStatusBar().removeStatusItem_(self.status)
            self.status = None
            self.target.owner = None

    def dispatch(self, operation, *args):
        AppHelper.callAfter(operation, *args)
