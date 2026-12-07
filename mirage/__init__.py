"""Mirage — Instant stateful local backend simulator from frontend/client code."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import load_config, write_default_config
from .exporter import build_openapi_spec, export_markdown, export_openapi, export_seed
from .extractors import SUPPORTED_ECOSYSTEMS
from .models import EndpointSpec, FieldSpec, GraphQLOp, MirageConfig, ModelSpec, RouteOverride, ScanResult
from .scanner import scan_project
from .server import MirageServer
from .store import DuplicateIDError, StateStore
from .synthesizer import DataSynthesizer

__version__ = "1.0.0"


def scan(path: str | Path, ignore_dirs: tuple[str, ...] = (), base_prefix: str = "") -> ScanResult:
    """Scan a project directory or file and return discovered endpoints, models, and GraphQL ops."""
    return scan_project(path, ignore_dirs=ignore_dirs, base_prefix=base_prefix)


def create_server(
    path: str | Path,
    host: str | None = None,
    port: int | None = None,
    seed: int | None = None,
    initial_count: int | None = None,
    delay_ms: int | None = None,
    error_rate: float | None = None,
    cors: bool | None = None,
    cors_origin: str | None = None,
    require_auth: bool | None = None,
    auth_token: str | None = None,
    base_prefix: str | None = None,
    graphql_endpoint: str | None = None,
    ignore_dirs: tuple[str, ...] | list[str] | None = None,
    routes: list[RouteOverride] | None = None,
    seed_data: dict[str, list[dict[str, Any]]] | None = None,
    config_path: str | Path | None = None,
    load_project_config: bool = True,
    quiet: bool = False,
) -> MirageServer:
    """Scan a project (loading mirage.json if present) and construct a ready-to-start MirageServer."""
    cfg = load_config(path, config_path) if (load_project_config or config_path is not None) else MirageConfig()

    if host is not None:
        cfg.host = host
    if port is not None:
        cfg.port = port
    if seed is not None:
        cfg.seed = seed
    if initial_count is not None:
        cfg.initial_count = initial_count
    if delay_ms is not None:
        cfg.delay_ms = delay_ms
    if error_rate is not None:
        cfg.error_rate = error_rate
    if cors is not None:
        cfg.cors = cors
    if cors_origin is not None:
        cfg.cors_origin = cors_origin
    if require_auth is not None:
        cfg.require_auth = require_auth
    if auth_token is not None:
        cfg.auth_token = auth_token
        if require_auth is None:
            cfg.require_auth = True
    if base_prefix is not None:
        cfg.base_prefix = base_prefix
    if graphql_endpoint is not None:
        cfg.graphql_endpoint = graphql_endpoint
    if ignore_dirs is not None:
        cfg.ignore_dirs = list(ignore_dirs)
    if routes is not None:
        cfg.routes = list(routes)
    if seed_data is not None:
        cfg.seed_data = seed_data

    result = scan_project(path, ignore_dirs=cfg.ignore_dirs, base_prefix=cfg.base_prefix)
    return MirageServer(result, config=cfg, quiet=quiet)


__all__ = [
    "__version__",
    "DataSynthesizer",
    "DuplicateIDError",
    "EndpointSpec",
    "FieldSpec",
    "GraphQLOp",
    "MirageConfig",
    "MirageServer",
    "ModelSpec",
    "RouteOverride",
    "SUPPORTED_ECOSYSTEMS",
    "ScanResult",
    "StateStore",
    "build_openapi_spec",
    "create_server",
    "export_markdown",
    "export_openapi",
    "export_seed",
    "load_config",
    "scan",
    "scan_project",
    "write_default_config",
]
