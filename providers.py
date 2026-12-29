"""Read-only quota fetchers for Codex, Antigravity (agy), and Zhipu GLM Coding Plan."""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

HOME = Path.home()
CODEX_AUTH_PATH = HOME / ".codex" / "auth.json"
CC_SWITCH_CODEX_AUTH_PATH = HOME / ".cc-switch" / "codex_oauth_auth.json"
ZCODE_PROVIDER_CONFIG_PATH = HOME / ".zcode" / "v2" / "provider_config.json"
AGY_DEFAULT_PATH = Path(os.environ.get("LOCALAPPDATA") or (HOME / "AppData" / "Local")) / "agy" / "bin" / "agy.exe"

OPENAI_USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"
OPENAI_TOKEN_URL = "https://auth.openai.com/oauth/token"
OPENAI_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
DEFAULT_ZHIPU_USAGE_URL = "https://open.bigmodel.cn/api/monitor/usage/quota/limit"

SUPPORTED_PROVIDERS = ("codex", "antigravity", "zhipu")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    if config_path is None:
        config_path = Path(__file__).resolve().parent / "config.json"
    if not config_path.exists():
        return {}
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _clamp_pct(value: float) -> int:
    return max(0, min(100, int(round(value))))


def _iso_to_unix(ts: str | None) -> int | None:
    if not ts:
        return None
    try:
        dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return None


def _open_request(req: urllib.request.Request, timeout: int):
    # A bundled Python on macOS cannot rely on the build machine's OpenSSL paths.
    if sys.platform == "darwin":
        import certifi

        context = ssl.create_default_context()
        context.load_verify_locations(certifi.where())
        return urllib.request.urlopen(req, timeout=timeout, context=context)
    return urllib.request.urlopen(req, timeout=timeout)


def _fetch_error(exc: Exception) -> str:
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, socket.gaierror):
        return "域名解析失败"
    if isinstance(reason, TimeoutError):
        return "连接超时"
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "证书验证失败"
    if isinstance(reason, ssl.SSLError):
        return "TLS 连接失败"
    if isinstance(reason, ConnectionResetError):
        return "连接被重置"
    if isinstance(reason, ConnectionRefusedError):
        return "连接被拒绝"
    if isinstance(exc, urllib.error.URLError) or isinstance(reason, OSError):
        code = getattr(reason, "winerror", None) or getattr(reason, "errno", None)
        return f"网络连接失败 ({code})" if code else "网络连接失败"
    return f"拉取失败 ({type(exc).__name__})"


def _agy_error(proc: subprocess.CompletedProcess) -> str:
    # Only expose known categories, never CLI output containing account details.
    text = f"{proc.stderr} {proc.stdout}".lower()
    for keywords, message in (
        (("no such host", "could not resolve", "name resolution"), "域名解析失败"),
        (("timeout", "timed out", "deadline exceeded"), "连接超时"),
        (("certificate", "x509"), "证书验证失败"),
        (("connection reset", "forcibly closed"), "连接被重置"),
        (("connection refused", "actively refused"), "连接被拒绝"),
        (("not logged in", "unauthenticated", "please login"), "请重新登录 agy"),
    ):
        if any(word in text for word in keywords):
            return message
    return f"agy 查询失败 ({proc.returncode})"


def _http_get_json(url: str, headers: dict[str, str], timeout: int = 15) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers, method="GET")
    with _open_request(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _read_codex_fallback_refresh_token() -> str | None:
    if not CC_SWITCH_CODEX_AUTH_PATH.exists():
        return None
    try:
        data = json.loads(CC_SWITCH_CODEX_AUTH_PATH.read_text(encoding="utf-8"))
        accounts = data.get("accounts")
        if isinstance(accounts, dict) and accounts:
            default_id = data.get("default_account_id")
            acct = accounts.get(default_id) if default_id in accounts else next(iter(accounts.values()))
            if isinstance(acct, dict):
                return acct.get("refresh_token")
        elif isinstance(accounts, list) and accounts:
            if isinstance(accounts[0], dict):
                return accounts[0].get("refresh_token")
    except Exception:
        return None
    return None


def _refresh_openai_token(refresh_token: str) -> str | None:
    body = urllib.parse.urlencode(
        {
            "grant_type": "refresh_token",
            "client_id": OPENAI_CLIENT_ID,
            "refresh_token": refresh_token,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        OPENAI_TOKEN_URL,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "codex-cli",
        },
        method="POST",
    )
    with _open_request(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    tok = data.get("access_token")
    return str(tok) if tok else None


def fetch_codex() -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "codex",
        "name": "Codex",
        "badge": "",
        "accent": "#10B981",
        "groups": [],
        "error": None,
    }
    try:
        if not CODEX_AUTH_PATH.exists():
            base["error"] = "未找到 ~/.codex/auth.json"
            return base

        auth_data = json.loads(CODEX_AUTH_PATH.read_text(encoding="utf-8"))
        tokens = auth_data.get("tokens") or {}
        access_token = tokens.get("access_token")
        account_id = tokens.get("account_id") or ""
        refresh_token = tokens.get("refresh_token") or _read_codex_fallback_refresh_token()

        if not access_token and not refresh_token:
            base["error"] = "未找到 Codex 登录凭据"
            return base

        def _query(tok: str) -> dict[str, Any]:
            headers = {
                "Authorization": f"Bearer {tok}",
                "User-Agent": "codex-cli",
                "Accept": "application/json",
            }
            if account_id:
                headers["ChatGPT-Account-Id"] = str(account_id)
            return _http_get_json(OPENAI_USAGE_URL, headers, timeout=15)

        try:
            if not access_token:
                raise urllib.error.HTTPError(OPENAI_USAGE_URL, 401, "Missing token", {}, None)
            payload = _query(str(access_token))
        except urllib.error.HTTPError as exc:
            if exc.code == 401 and refresh_token:
                new_token = _refresh_openai_token(str(refresh_token))
                if not new_token:
                    base["error"] = "登录已过期，请在 Codex 重新登录"
                    return base
                payload = _query(new_token)
            else:
                raise

        plan_type = payload.get("plan_type")
        if isinstance(plan_type, str) and plan_type:
            base["badge"] = plan_type.capitalize()

        rate_limit = payload.get("rate_limit") or {}
        windows: list[dict[str, Any]] = []
        primary = rate_limit.get("primary_window")
        if isinstance(primary, dict) and primary.get("used_percent") is not None:
            windows.append(
                {
                    "label": "5h",
                    "remaining_pct": _clamp_pct(100.0 - float(primary["used_percent"])),
                    "reset_at": int(primary["reset_at"]) if primary.get("reset_at") else None,
                }
            )
        secondary = rate_limit.get("secondary_window")
        if isinstance(secondary, dict) and secondary.get("used_percent") is not None:
            windows.append(
                {
                    "label": "周",
                    "remaining_pct": _clamp_pct(100.0 - float(secondary["used_percent"])),
                    "reset_at": int(secondary["reset_at"]) if secondary.get("reset_at") else None,
                }
            )

        if not windows:
            base["error"] = "未返回配额窗口数据"
            return base

        base["groups"] = [{"label": None, "windows": windows}]
        return base
    except urllib.error.HTTPError as exc:
        base["error"] = f"接口错误 ({exc.code})"
        return base
    except Exception as exc:
        base["error"] = _fetch_error(exc)
        return base


def _resolve_agy_path() -> str | None:
    if sys.platform == "darwin":
        # Finder launches do not inherit the user's interactive shell PATH.
        candidates = [
            HOME / ".local/bin/agy", HOME / ".agy/bin/agy",
            HOME / ".antigravity/antigravity/bin/agy",
            Path("/opt/homebrew/bin/agy"), Path("/usr/local/bin/agy"),
            Path("/Applications/Antigravity.app/Contents/Resources/app/bin/agy"),
        ]
        return shutil.which("agy") or next(
            (str(path) for path in candidates if path.is_file() and os.access(path, os.X_OK)), None
        )
    if AGY_DEFAULT_PATH.exists():
        return str(AGY_DEFAULT_PATH)
    return shutil.which("agy")


def _parse_agy_json(stdout: str) -> dict[str, Any]:
    text = stdout.strip()
    if not text:
        raise ValueError("empty agy output")
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            obj = json.loads(stripped)
            if isinstance(obj, dict) and "command" in obj:
                return obj
        except json.JSONDecodeError:
            continue
    raise ValueError("could not locate JSON payload in agy output")


def fetch_antigravity(config: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = config or {}
    cfg_plan = cfg.get("antigravity_plan")
    base: dict[str, Any] = {
        "id": "antigravity",
        "name": "反重力",
        "badge": cfg_plan.strip() if isinstance(cfg_plan, str) and cfg_plan.strip() else "",
        "accent": "#60A5FA",
        "groups": [],
        "error": None,
    }
    try:
        agy_path = _resolve_agy_path()
        if not agy_path:
            base["error"] = "未找到 agy CLI"
            return base

        kwargs: dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": 25,
        }
        if os.name == "nt":
            kwargs["creationflags"] = CREATE_NO_WINDOW

        proc = subprocess.run(
            [agy_path, "usage", "--json"],
            **kwargs,
        )
        if proc.returncode != 0:
            base["error"] = _agy_error(proc)
            return base

        payload = _parse_agy_json(proc.stdout)
        if payload.get("status") != "SUCCESS":
            base["error"] = "agy 未返回成功状态"
            return base

        cmd_data = (payload.get("command") or {}).get("data") or {}
        if not base["badge"]:
            for key in ("plan", "tier"):
                val = cmd_data.get(key)
                if isinstance(val, str) and val.strip():
                    base["badge"] = val.strip()
                    break

        raw_groups = cmd_data.get("groups") or []
        groups_out: list[dict[str, Any]] = []

        for g in raw_groups:
            if not isinstance(g, dict):
                continue
            gname = str(g.get("name") or "")
            gname_l = gname.lower()
            if "gemini" in gname_l:
                label = "Gemini"
            elif "claude" in gname_l or "gpt" in gname_l:
                label = "Claude / GPT"
            else:
                label = gname

            buckets = g.get("buckets") or []
            five_h = None
            weekly = None
            for b in buckets:
                if not isinstance(b, dict):
                    continue
                bid = str(b.get("id") or "").lower()
                window_type = str(b.get("window") or "").lower()
                frac = b.get("remaining_fraction")
                if frac is None:
                    continue
                entry = {
                    "remaining_pct": _clamp_pct(float(frac) * 100.0),
                    "reset_at": _iso_to_unix(b.get("reset_time")),
                }
                if window_type == "5h" or "5h" in bid:
                    five_h = {"label": "5h", **entry}
                elif window_type == "weekly" or "weekly" in bid:
                    weekly = {"label": "周", **entry}

            windows = [w for w in (five_h, weekly) if w is not None]
            if windows:
                groups_out.append({"label": label, "windows": windows})

        if not groups_out:
            base["error"] = "未返回配额分组数据"
            return base

        groups_out.sort(key=lambda item: 0 if item["label"] == "Gemini" else (1 if item["label"] == "Claude / GPT" else 2))
        base["groups"] = groups_out
        return base
    except subprocess.TimeoutExpired:
        base["error"] = "查询超时"
        return base
    except Exception as exc:
        base["error"] = _fetch_error(exc)
        return base


def _resolve_zhipu_api_key(config: dict[str, Any]) -> str | None:
    cfg_key = config.get("zhipu_api_key")
    if isinstance(cfg_key, str) and cfg_key.strip():
        return cfg_key.strip()

    for env_name in ("ZHIPU_API_KEY", "BIGMODEL_API_KEY"):
        env_val = os.environ.get(env_name)
        if env_val and env_val.strip():
            return env_val.strip()

    if ZCODE_PROVIDER_CONFIG_PATH.exists():
        cfg = json.loads(ZCODE_PROVIDER_CONFIG_PATH.read_text(encoding="utf-8"))
        rules = (((cfg.get("config") or {}).get("providerConfigRules") or {}).get("providerRules")) or []
        for r in rules:
            if isinstance(r, dict) and r.get("providerId") == "bigmodel-api":
                api_key = ((r.get("config") or {}).get("access") or {}).get("apiKey")
                if api_key and str(api_key).strip():
                    return str(api_key).strip()
    return None


def fetch_zhipu(config: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = config or {}
    base: dict[str, Any] = {
        "id": "zhipu",
        "name": "智谱",
        "badge": "GLM",
        "accent": "#818CF8",
        "groups": [],
        "error": None,
    }
    try:
        api_key = _resolve_zhipu_api_key(cfg)
        if not api_key:
            base["error"] = "未找到智谱 Key（可在 config.json 或 ZHIPU_API_KEY 配置）"
            return base

        usage_url = str(cfg.get("zhipu_usage_url") or DEFAULT_ZHIPU_USAGE_URL).strip()
        payload = _http_get_json(
            usage_url,
            {
                "Authorization": api_key,
                "Accept-Language": "en-US,en",
                "Content-Type": "application/json",
            },
            timeout=15,
        )
        if not payload.get("success") or not isinstance(payload.get("data"), dict):
            base["error"] = str(payload.get("msg") or "接口返回异常")
            return base

        data = payload["data"]
        level = data.get("level")
        if isinstance(level, str) and level:
            base["badge"] = f"GLM {level.upper()}"

        five_h = None
        weekly = None
        for item in data.get("limits") or []:
            if not isinstance(item, dict) or item.get("type") != "TOKENS_LIMIT":
                continue
            pct = item.get("percentage")
            if pct is None:
                continue
            reset_ms = item.get("nextResetTime")
            reset_at = int(reset_ms // 1000) if isinstance(reset_ms, (int, float)) else None
            entry = {
                "remaining_pct": _clamp_pct(100.0 - float(pct)),
                "reset_at": reset_at,
            }
            unit = item.get("unit")
            number = item.get("number")
            if unit == 3 and number == 5:
                five_h = {"label": "5h", **entry}
            elif unit == 6 and number == 1:
                weekly = {"label": "周", **entry}

        windows = [w for w in (five_h, weekly) if w is not None]
        if not windows:
            base["error"] = "未返回 Token 配额窗口"
            return base

        base["groups"] = [{"label": None, "windows": windows}]
        return base
    except urllib.error.HTTPError as exc:
        base["error"] = f"接口错误 ({exc.code})"
        return base
    except Exception as exc:
        base["error"] = _fetch_error(exc)
        return base


def fetch_all(config: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = config if config is not None else load_config()
    raw_enabled = cfg.get("providers")
    if isinstance(raw_enabled, list):
        enabled = [str(p).strip().lower() for p in raw_enabled if str(p).strip().lower() in SUPPORTED_PROVIDERS]
    else:
        enabled = list(SUPPORTED_PROVIDERS)
    if not enabled:
        enabled = list(SUPPORTED_PROVIDERS)

    # Deduplicate while preserving order
    enabled = list(dict.fromkeys(enabled))

    fetcher_map = {
        "codex": fetch_codex,
        "antigravity": lambda: fetch_antigravity(cfg),
        "zhipu": lambda: fetch_zhipu(cfg),
    }
    results: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(enabled)) as executor:
        future_map = {executor.submit(fetcher_map[key]): key for key in enabled}
        for fut in concurrent.futures.as_completed(future_map):
            key = future_map[fut]
            try:
                results[key] = fut.result()
            except Exception as exc:
                results[key] = {
                    "id": key,
                    "name": key,
                    "badge": "",
                    "accent": "#94A3B8",
                    "groups": [],
                    "error": _fetch_error(exc),
                }

    ordered = [results[k] for k in enabled if k in results]
    return {
        "fetched_at": int(time.time()),
        "providers": ordered,
    }


if __name__ == "__main__":
    print(json.dumps(fetch_all(), ensure_ascii=False, indent=2))
