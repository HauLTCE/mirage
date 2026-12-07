"""Configuration loading and initialization for mirage.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import MirageConfig, RouteOverride

DEFAULT_CONFIG_FILENAME = "mirage.json"


def _as_int(raw: dict[str, Any], key: str, default: int, *, min_val: int | None = None, max_val: int | None = None) -> int:
    val = raw.get(key, default)
    if val is None or isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"Invalid config value for '{key}': expected an integer, got {val!r}")
    if min_val is not None and val < min_val:
        raise ValueError(f"Invalid config value for '{key}': must be >= {min_val}, got {val}")
    if max_val is not None and val > max_val:
        raise ValueError(f"Invalid config value for '{key}': must be <= {max_val}, got {val}")
    return val


def _as_float(raw: dict[str, Any], key: str, default: float, *, min_val: float | None = None, max_val: float | None = None) -> float:
    val = raw.get(key, default)
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"Invalid config value for '{key}': expected a number, got {val!r}")
    fval = float(val)
    if min_val is not None and fval < min_val:
        raise ValueError(f"Invalid config value for '{key}': must be >= {min_val}, got {fval}")
    if max_val is not None and fval > max_val:
        raise ValueError(f"Invalid config value for '{key}': must be <= {max_val}, got {fval}")
    return fval


def _as_bool(raw: dict[str, Any], key: str, default: bool) -> bool:
    val = raw.get(key, default)
    if not isinstance(val, bool):
        raise ValueError(f"Invalid config value for '{key}': expected a boolean, got {val!r}")
    return val


def _as_str(raw: dict[str, Any], key: str, default: str) -> str:
    val = raw.get(key, default)
    if not isinstance(val, str):
        raise ValueError(f"Invalid config value for '{key}': expected a string, got {val!r}")
    return val


def load_config(project_dir: str | Path, config_path: str | Path | None = None) -> MirageConfig:
    """Load mirage.json if present; raise FileNotFoundError if explicit config_path is missing."""
    if config_path is not None:
        target = Path(config_path)
        if not target.is_file():
            raise FileNotFoundError(f"Config file not found: {target}")
    else:
        base = Path(project_dir)
        target = (base.parent if base.is_file() else base) / DEFAULT_CONFIG_FILENAME
        if not target.is_file():
            return MirageConfig()

    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {target}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ValueError(f"Invalid mirage config in {target}: expected a JSON object")

    raw_routes = raw.get("routes", [])
    if not isinstance(raw_routes, list):
        raise ValueError(f"Invalid config value for 'routes' in {target}: expected a list")

    routes: list[RouteOverride] = []
    for idx, item in enumerate(raw_routes):
        if not isinstance(item, dict) or "path" not in item or not isinstance(item["path"], str):
            raise ValueError(f"Invalid route override at routes[{idx}] in {target}: expected object with string 'path'")
        raw_headers = item.get("headers", {})
        if raw_headers is None:
            raw_headers = {}
        if not isinstance(raw_headers, dict):
            raise ValueError(f"Invalid headers at routes[{idx}] in {target}: expected object")
        req_auth = item.get("requires_auth")
        if req_auth is not None and not isinstance(req_auth, bool):
            raise ValueError(f"Invalid requires_auth at routes[{idx}] in {target}: expected boolean or null")
        routes.append(
            RouteOverride(
                method=_as_str(item, "method", "GET").upper(),
                path=item["path"],
                status=_as_int(item, "status", 200, min_val=100, max_val=599),
                response=item.get("response"),
                headers={str(k): str(v) for k, v in raw_headers.items()},
                delay_ms=_as_int(item, "delay_ms", 0, min_val=0),
                requires_auth=req_auth,
            )
        )

    seed_data: dict[str, list[dict[str, Any]]] = {}
    raw_seed = raw.get("seed_data", {})
    if raw_seed is not None:
        if not isinstance(raw_seed, dict):
            raise ValueError(f"Invalid config value for 'seed_data' in {target}: expected object")
        for col, rows in raw_seed.items():
            if not isinstance(rows, list):
                raise ValueError(f"Invalid seed_data['{col}'] in {target}: expected list of objects")
            seed_data[str(col)] = [r for r in rows if isinstance(r, dict)]

    raw_ignore = raw.get("ignore_dirs", [])
    if not isinstance(raw_ignore, list):
        raise ValueError(f"Invalid config value for 'ignore_dirs' in {target}: expected list")

    raw_token = raw.get("auth_token")
    if raw_token is not None and not isinstance(raw_token, str):
        raise ValueError(f"Invalid config value for 'auth_token' in {target}: expected string or null")

    return MirageConfig(
        host=_as_str(raw, "host", "127.0.0.1"),
        port=_as_int(raw, "port", 8080, min_val=0, max_val=65535),
        seed=_as_int(raw, "seed", 42),
        initial_count=_as_int(raw, "initial_count", 5, min_val=0),
        delay_ms=_as_int(raw, "delay_ms", 0, min_val=0),
        error_rate=_as_float(raw, "error_rate", 0.0, min_val=0.0, max_val=1.0),
        cors=_as_bool(raw, "cors", True),
        cors_origin=_as_str(raw, "cors_origin", "*"),
        require_auth=_as_bool(raw, "require_auth", False),
        auth_token=raw_token,
        base_prefix=_as_str(raw, "base_prefix", ""),
        graphql_endpoint=_as_str(raw, "graphql_endpoint", "/graphql"),
        ignore_dirs=[str(d) for d in raw_ignore],
        routes=routes,
        seed_data=seed_data,
        max_body_bytes=_as_int(raw, "max_body_bytes", 10 * 1024 * 1024, min_val=1024),
        default_page_limit=_as_int(raw, "default_page_limit", 20, min_val=1),
        allow_admin_remote=_as_bool(raw, "allow_admin_remote", False),
    )


def write_default_config(target_path: str | Path, overwrite: bool = False) -> Path:
    """Write a starter mirage.json template."""
    dest = Path(target_path)
    if dest.is_dir():
        dest = dest / DEFAULT_CONFIG_FILENAME
    if dest.exists() and not overwrite:
        raise FileExistsError(f"{dest} already exists (pass --force to overwrite)")

    dest.parent.mkdir(parents=True, exist_ok=True)

    template = {
        "host": "127.0.0.1",
        "port": 8080,
        "seed": 42,
        "initial_count": 5,
        "delay_ms": 0,
        "error_rate": 0.0,
        "cors": True,
        "cors_origin": "*",
        "require_auth": False,
        "auth_token": None,
        "base_prefix": "",
        "graphql_endpoint": "/graphql",
        "ignore_dirs": [],
        "routes": [
            {
                "method": "GET",
                "path": "/api/health",
                "status": 200,
                "response": {"status": "ok", "service": "mirage"},
            }
        ],
        "seed_data": {},
    }
    dest.write_text(json.dumps(template, indent=2) + "\n", encoding="utf-8")
    return dest
