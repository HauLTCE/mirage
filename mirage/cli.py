"""Zero-dependency CLI for Mirage."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Sequence

from . import __version__ as VERSION
from .config import load_config, write_default_config
from .exporter import export_markdown, export_openapi, export_seed
from .extractors import SUPPORTED_ECOSYSTEMS
from .models import MirageConfig, ScanResult
from .scanner import scan_project
from .server import MirageServer


def _print_scan_table(result: ScanResult) -> None:
    print(f"Scanned {result.files_scanned} files in {result.root_dir}")
    ecos = ", ".join(result.ecosystems_detected) if result.ecosystems_detected else "none"
    print(f"Ecosystems: {ecos}")
    print(f"Endpoints:  {len(result.endpoints)}   Models: {len(result.models)}   GraphQL ops: {len(result.graphql_ops)}")
    print()

    if result.endpoints:
        print(f"{'METHOD':<8} {'PATH':<34} {'COLLECTION':<14} {'MODEL':<16} SOURCE")
        print(f"{'-'*6:<8} {'-'*32:<34} {'-'*12:<14} {'-'*14:<16} {'-'*18}")
        for ep in result.endpoints:
            src = f"{ep.source_file}:{ep.line_number}" if ep.source_file else "-"
            print(f"{ep.method:<8} {ep.path:<34} {ep.collection:<14} {(ep.response_model or '-'):<16} {src}")

    if result.graphql_ops:
        print("\nGraphQL Operations:")
        for op in result.graphql_ops:
            fields = ", ".join(op.selection_fields[:6])
            print(f"  {op.op_type:<9} {op.name} -> {op.root_field} {{ {fields} }}")

    if result.models:
        print("\nInferred Models:")
        for name, mspec in result.models.items():
            fnames = ", ".join(list(mspec.fields.keys())[:8])
            print(f"  {name} ({mspec.language}): {fnames}")

    if result.warnings:
        print("\nWarnings:")
        for w in result.warnings:
            print(f"  - {w}")


def _cmd_scan(args: argparse.Namespace) -> int:
    cfg = load_config(args.path, args.config)
    prefix = args.prefix if args.prefix is not None else cfg.base_prefix
    result = scan_project(args.path, ignore_dirs=cfg.ignore_dirs, base_prefix=prefix)
    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        _print_scan_table(result)
    return 0


def _cmd_spin(args: argparse.Namespace) -> int:
    cfg = load_config(args.path, args.config)
    if args.host:
        cfg.host = args.host
    if args.port is not None:
        cfg.port = args.port
    if args.seed is not None:
        cfg.seed = args.seed
    if args.count is not None:
        cfg.initial_count = args.count
    if args.delay is not None:
        cfg.delay_ms = args.delay
    if args.error_rate is not None:
        if not (0.0 <= args.error_rate <= 1.0):
            raise ValueError("--error-rate must be between 0.0 and 1.0")
        cfg.error_rate = args.error_rate
    if args.no_cors:
        cfg.cors = False
    if args.require_auth:
        cfg.require_auth = True
    if args.auth_token is not None:
        cfg.auth_token = args.auth_token
        cfg.require_auth = True

    if args.state_file:
        state_path = Path(args.state_file)
        if not state_path.is_file():
            raise FileNotFoundError(f"State file not found: {args.state_file}")

    prefix = args.prefix if args.prefix is not None else cfg.base_prefix
    result = scan_project(args.path, ignore_dirs=cfg.ignore_dirs, base_prefix=prefix)
    server = MirageServer(result, config=cfg, quiet=args.quiet)

    if args.state_file:
        server.store.load_snapshot(args.state_file)

    if not args.quiet:
        display_url = f"http://127.0.0.1:{server.port}" if server.host == "0.0.0.0" else server.url  # noqa: S104
        print(f"mirage v{VERSION} listening on {server.url}")
        if display_url != server.url:
            print(f"  Local URL: {display_url}")
        print(
            f"  Scanned {result.files_scanned} files -> {len(result.endpoints)} REST endpoints, "
            f"{len(result.models)} models, {len(result.graphql_ops)} GraphQL ops"
        )
        print(
            f"  Admin: {display_url}/__mirage/routes | {display_url}/__mirage/state | "
            f"{display_url}/__mirage/openapi.json"
        )
        print("  Press Ctrl+C to stop.\n")

    try:
        server.serve_forever()
    finally:
        if args.save_state:
            server.store.save_snapshot(args.save_state)
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    cfg = load_config(args.path, args.config)
    prefix = args.prefix if args.prefix is not None else cfg.base_prefix
    result = scan_project(args.path, ignore_dirs=cfg.ignore_dirs, base_prefix=prefix)
    fmt = args.format.lower()
    if fmt == "openapi":
        content = export_openapi(result, out_path=args.out, config=cfg)
    elif fmt == "seed":
        seed_val = args.seed if args.seed is not None else cfg.seed
        count_val = args.count if args.count is not None else cfg.initial_count
        content = export_seed(
            result,
            seed=seed_val,
            initial_count=count_val,
            out_path=args.out,
            seed_data=cfg.seed_data,
        )
    elif fmt == "markdown":
        content = export_markdown(result, out_path=args.out)
    else:
        print(f"Unsupported export format: {args.format}", file=sys.stderr)
        return 2

    if args.out:
        print(f"Wrote {fmt} export to {args.out}")
    else:
        print(content, end="")
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    try:
        dest = write_default_config(args.path, overwrite=args.force)
    except FileExistsError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Created {dest}")
    return 0


def _cmd_ecosystems(args: argparse.Namespace) -> int:
    if args.json:
        print(json.dumps(SUPPORTED_ECOSYSTEMS, indent=2))
        return 0
    print(f"{'ECOSYSTEM':<28} {'CLIENTS / PATTERNS':<46} SCHEMAS")
    print(f"{'-'*26:<28} {'-'*44:<46} {'-'*24}")
    for eco in SUPPORTED_ECOSYSTEMS:
        print(f"{eco['name']:<28} {eco['clients']:<46} {eco['schemas']}")
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    """Run a self-contained end-to-end demo against a temporary React + TypeScript sample project."""
    with tempfile.TemporaryDirectory(prefix="mirage_demo_") as tmp:
        root = Path(tmp)
        (root / "types.ts").write_text(
            "export interface Product {\n"
            "  id: number;\n"
            "  title: string;\n"
            "  price: number;\n"
            "  inStock: boolean;\n"
            "}\n",
            encoding="utf-8",
        )
        (root / "api.ts").write_text(
            "import axios from 'axios';\n"
            "export const listProducts = () => axios.get<Product[]>('/api/products');\n"
            "export const createProduct = (p: Product) => axios.post<Product>('/api/products', p);\n"
            "export const getProduct = (id: number) => fetch(`/api/products/${id}`);\n",
            encoding="utf-8",
        )
        result = scan_project(root)
        cfg = MirageConfig(host="127.0.0.1", port=0, seed=42, initial_count=3)
        with MirageServer(result, config=cfg, quiet=True) as srv:
            with urllib.request.urlopen(f"{srv.url}/api/products") as resp:  # noqa: S310 - localhost demo
                initial = json.loads(resp.read().decode("utf-8"))
            req = urllib.request.Request(  # noqa: S310 - localhost demo
                f"{srv.url}/api/products",
                data=json.dumps({"title": "Mechanical Keyboard", "price": 129.0, "inStock": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:  # noqa: S310 - localhost demo
                created = json.loads(resp.read().decode("utf-8"))
            with urllib.request.urlopen(f"{srv.url}/api/products") as resp:  # noqa: S310 - localhost demo
                after_post = json.loads(resp.read().decode("utf-8"))

        summary = {
            "endpoints_discovered": len(result.endpoints),
            "models_discovered": list(result.models.keys()),
            "initial_count": len(initial),
            "created_item": created,
            "count_after_post": len(after_post),
        }
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print(f"Mirage demo passed: discovered {summary['endpoints_discovered']} endpoints and model(s) {summary['models_discovered']}.")
            print(f"  GET  /api/products -> {summary['initial_count']} seeded items")
            print(f"  POST /api/products -> created id={created['id']} ({created['title']})")
            print(f"  GET  /api/products -> {summary['count_after_post']} items (state persisted)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mirage",
        description="Instant stateful local backend simulator inferred directly from your frontend, mobile, or client codebase.",
    )
    parser.add_argument("--version", action="version", version=f"mirage {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    # scan
    p_scan = sub.add_parser("scan", help="Scan a project and print discovered routes, models, and GraphQL ops")
    p_scan.add_argument("path", nargs="?", default=".", help="Project directory or file to scan (default: .)")
    p_scan.add_argument("--config", help="Path to mirage.json config file")
    p_scan.add_argument("--prefix", help="Optional path prefix to prepend to discovered routes")
    p_scan.add_argument("--json", action="store_true", help="Output scan results as JSON")
    p_scan.set_defaults(func=_cmd_scan)

    # spin
    p_spin = sub.add_parser("spin", help="Scan a project and launch the stateful local mock server")
    p_spin.add_argument("path", nargs="?", default=".", help="Project directory or file to scan (default: .)")
    p_spin.add_argument("--host", help="Bind host (default: 127.0.0.1)")
    p_spin.add_argument("--port", type=int, help="Bind port (default: 8080)")
    p_spin.add_argument("--seed", type=int, help="Deterministic RNG seed (default: 42)")
    p_spin.add_argument("--count", type=int, help="Initial seeded records per collection (default: 5)")
    p_spin.add_argument("--delay", type=int, help="Simulated response latency in milliseconds")
    p_spin.add_argument("--error-rate", type=float, help="Simulated transient 503 error rate (0.0 to 1.0)")
    p_spin.add_argument("--no-cors", action="store_true", help="Disable automatic CORS headers")
    p_spin.add_argument("--require-auth", action="store_true", help="Require Authorization or X-API-Key header")
    p_spin.add_argument("--auth-token", help="Specific expected Bearer token or API key")
    p_spin.add_argument("--prefix", help="Optional path prefix to prepend to discovered routes")
    p_spin.add_argument("--config", help="Path to mirage.json config file")
    p_spin.add_argument("--state-file", help="Load initial state from a JSON snapshot file")
    p_spin.add_argument("--save-state", help="Save final state snapshot to JSON on shutdown")
    p_spin.add_argument("--quiet", action="store_true", help="Suppress request and startup logs")
    p_spin.set_defaults(func=_cmd_spin)

    # export
    p_exp = sub.add_parser("export", help="Export OpenAPI 3.1 spec, seed JSON, or Markdown docs")
    p_exp.add_argument("path", nargs="?", default=".", help="Project directory or file to scan (default: .)")
    p_exp.add_argument("--format", choices=["openapi", "seed", "markdown"], default="openapi", help="Output format")
    p_exp.add_argument("--out", help="Write output to a file instead of stdout")
    p_exp.add_argument("--seed", type=int, help="Seed for 'seed' format")
    p_exp.add_argument("--count", type=int, help="Records per collection for 'seed' format")
    p_exp.add_argument("--prefix", help="Optional path prefix")
    p_exp.add_argument("--config", help="Path to mirage.json config file")
    p_exp.set_defaults(func=_cmd_export)

    # init
    p_init = sub.add_parser("init", help="Create a starter mirage.json configuration file")
    p_init.add_argument("path", nargs="?", default=".", help="Target directory or file path (default: .)")
    p_init.add_argument("--force", action="store_true", help="Overwrite an existing mirage.json")
    p_init.set_defaults(func=_cmd_init)

    # ecosystems
    p_eco = sub.add_parser("ecosystems", help="List all supported client ecosystems and schema formats")
    p_eco.add_argument("--json", action="store_true", help="Output as JSON")
    p_eco.set_defaults(func=_cmd_ecosystems)

    # demo
    p_demo = sub.add_parser("demo", help="Run a self-contained local demo showing scan + stateful CRUD")
    p_demo.add_argument("--json", action="store_true", help="Output demo results as JSON")
    p_demo.set_defaults(func=_cmd_demo)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
