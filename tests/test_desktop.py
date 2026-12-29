import json
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import Mock, patch

import app
import providers


class DesktopTests(unittest.TestCase):
    def test_automation_uses_same_local_api_as_ui(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.multiple(app, STATE_PATH=root / "state.json", CACHE_PATH=root / "cache.json",
                                CONFIG_PATH=root / "config.json"):
                context = app.AppContext(dict(app.DEFAULT_STATE), {})
                context.mac = Mock()
                server, port = app.start_local_server(context)
                try:
                    def request(key, payload=None):
                        body = None if payload is None else json.dumps(payload).encode()
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/{key}", body, timeout=5) as res:
                            return json.load(res)

                    self.assertEqual(request("init")["platform"], sys.platform)
                    self.assertFalse(request("pin", {})["on_top"])
                    context.mac.dispatch.assert_called_with(context.mac.set_topmost, False)
                    for height, expected in ((48, 48), (225, 225), (900, 720), (1, 34)):
                        self.assertTrue(request("fit", {"height": height})["ok"])
                        context.mac.dispatch.assert_called_with(context.mac.fit_size, expected, app.WINDOW_WIDTH)
                    self.assertTrue(request("fit", {"height": 44, "wide": True})["ok"])
                    context.mac.dispatch.assert_called_with(context.mac.fit_size, 44, app.CAPSULE_WIDTH)
                    self.assertTrue(request("collapse", {"collapsed": True})["collapsed"])
                    self.assertEqual(request("theme", {})["theme"], "light")
                    context.store_position(-30, 40)
                    state = request("init")["state"]
                    self.assertEqual(state, app.load_json(root / "state.json", {}))
                    self.assertEqual((state["x"], state["y"]), (-30, 40))
                    self.assertTrue(state["collapsed"])
                finally:
                    server.shutdown()
                    server.server_close()

    def test_refresh_preserves_last_success_per_service(self):
        good = {"id": "antigravity", "groups": [{"label": "Gemini"}, {"label": "Claude"}]}
        cache = {"fetched_at": 100, "providers": [good]}
        for now in (200, 300):
            failed = {"id": "antigravity", "error": "查询超时", "groups": []}
            fresh = {"id": "codex", "groups": [{"label": None}]}
            data = {"fetched_at": now, "providers": [fresh, failed]}
            app.restore_failed_groups(data, cache)
            self.assertEqual(failed["groups"], good["groups"])
            self.assertEqual(failed["cached_at"], 100)
            self.assertNotIn("cached_at", fresh)
            cache = data
        recovered = {"providers": [good.copy()], "fetched_at": 400}
        app.restore_failed_groups(recovered, cache)
        self.assertNotIn("cached_at", recovered["providers"][0])

    def test_fetch_errors_are_classified_without_raw_output(self):
        with patch.object(providers, "_resolve_agy_path", return_value="agy"), \
                patch("subprocess.run", return_value=Mock(returncode=1, stdout="", stderr="secret: no such host")):
            self.assertEqual(providers.fetch_antigravity()["error"], "域名解析失败")
        with patch.object(providers, "_http_get_json", side_effect=urllib.error.URLError(TimeoutError())):
            self.assertEqual(providers.fetch_zhipu({"zhipu_api_key": "mock"})["error"], "连接超时")

    def test_finder_uses_user_local_cli_if_path_is_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / ".local/bin/agy"
            binary.parent.mkdir(parents=True)
            binary.touch()
            binary.chmod(0o755)
            with patch.object(providers, "HOME", Path(directory)), patch.object(sys, "platform", "darwin"), \
                    patch("shutil.which", return_value=None):
                self.assertEqual(providers._resolve_agy_path(), str(binary))

    @unittest.skipUnless(sys.platform == "darwin", "Cocoa only")
    def test_mac_lock_and_resource_paths(self):
        import mac_window

        self.assertNotEqual(app.APP_DIR, app.RESOURCE_DIR)
        self.assertTrue(app.UI_PATH.is_file())
        with tempfile.TemporaryDirectory() as directory:
            with mac_window.lock_instance(Path(directory)):
                self.assertIsNone(mac_window.lock_instance(Path(directory)))
            with mac_window.lock_instance(Path(directory)):
                pass

    @unittest.skipUnless(sys.platform == "darwin", "Cocoa only")
    def test_native_mac_window_and_menu(self):
        import AppKit as ak
        from mac_window import MacWindow

        application = ak.NSApplication.sharedApplication()
        previous_policy = application.activationPolicy()
        context = Mock(state=dict(app.DEFAULT_STATE))
        window = ak.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((100, 100), (316, 225)), ak.NSWindowStyleMaskBorderless, ak.NSBackingStoreBuffered, False
        )
        window.setReleasedWhenClosed_(False)
        desktop = MacWindow(context)
        try:
            desktop.attach(Mock(native=window))
            self.assertTrue(context._tray_ready)
            self.assertEqual(window.level(), ak.NSFloatingWindowLevel)
            desktop.set_topmost(False)
            self.assertEqual(window.level(), ak.NSNormalWindowLevel)
            self.assertEqual(desktop.pin.state(), 0)
            top = ak.NSMaxY(window.frame())
            right = ak.NSMaxX(window.frame())
            for height, width in ((44, app.CAPSULE_WIDTH), (225, app.WINDOW_WIDTH)):
                desktop.fit_size(height, width)
                self.assertEqual(window.frame().size.width, width)
                self.assertEqual(ak.NSMaxX(window.frame()), right)
                self.assertEqual(window.frame().size.height, height)
                self.assertEqual(ak.NSMaxY(window.frame()), top)
            desktop.drag_start()
            desktop.drag_end()
            context.store_position.assert_called_once()
            x, y = context.store_position.call_args.args
            context.state.update(x=x, y=y)
            window.setFrameOrigin_((20, 20))
            desktop.restore_position()
            self.assertAlmostEqual(ak.NSMaxY(window.frame()), y, delta=1)
            window.orderFrontRegardless()
            desktop.target.toggleWindow_(None)
            self.assertFalse(window.isVisible())
            desktop.target.toggleWindow_(None)
            self.assertTrue(window.isVisible())
        finally:
            desktop.dispose()
            window.close()
            application.setActivationPolicy_(previous_policy)
