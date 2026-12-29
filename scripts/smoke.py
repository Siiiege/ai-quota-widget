"""Exercise a packaged desktop app on a fresh, credential-free hosted runner."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request


def find_port(process):
    if sys.platform == "darwin":
        result = subprocess.run(
            ["lsof", "-nP", "-a", "-p", str(process.pid), "-iTCP", "-sTCP:LISTEN"],
            capture_output=True, text=True,
        )
        match = re.search(r"127\.0\.0\.1:(\d+) ", result.stdout)
        return int(match[1]) if match else None
    import psutil

    # The one-file bootloader starts a child process for the application.
    for child in psutil.Process(process.pid).children():
        for conn in child.net_connections(kind="tcp"):
            if conn.status == "LISTEN" and conn.laddr.ip == "127.0.0.1":
                return conn.laddr.port
    return None


def main():
    if os.getenv("GITHUB_ACTIONS") != "true":
        raise SystemExit("Only run on a clean GitHub-hosted runner")
    if sys.platform == "darwin":
        binary = Path("dist/AI-Quota-Widget.app/Contents/MacOS/AI-Quota-Widget")
        data = Path.home() / "Library/Application Support/AI-Quota-Widget"
    else:
        binary = Path("dist/AI-Quota-Widget.exe")
        data = binary.parent
    cache = data / "cache.json"
    assert not cache.exists()
    proc = subprocess.Popen([str(binary.resolve())])
    try:
        deadline = time.monotonic() + 75
        while not cache.exists():
            if proc.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"Initial webview refresh failed (exit={proc.poll()})")
            time.sleep(0.5)
        port = find_port(proc)
        assert port, "Missing local app server"

        def request(action, payload=None):
            body = None if payload is None else json.dumps(payload).encode()
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/{action}", body, timeout=5) as response:
                return json.load(response)

        initial = request("init")
        assert initial["platform"] == sys.platform and initial["tray_ready"], "Tray unavailable"
        assert initial["cache"]["providers"]
        for height in (44, 228):
            assert request("fit", {"height": height, "wide": height == 44})["ok"]
            time.sleep(0.3)
        assert request("pin", {})["on_top"] is False
        assert request("collapse", {"collapsed": True})["collapsed"]
        assert request("minimize", {})["ok"]
        time.sleep(0.5)
        assert request("close", {})["ok"]
        assert proc.wait(timeout=20) == 0
        state = json.loads((data / "state.json").read_text(encoding="utf-8"))
        assert state["collapsed"] and state["x"] is not None
        print("Packaged app loaded, initialized tray, saved position and exited.")
    finally:
        if proc.poll() is None:
            proc.terminate()
        log = data / "widget.log"
        if log.exists():
            print(log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
