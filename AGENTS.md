# AGENTS.md — `mirage` CLI Reference

Instant stateful local mock backend inferred directly from frontend, mobile, or client codebases (REST + GraphQL).

## Global Flags
- `--version` — Print `mirage <version>`.
- `-h, --help` — Show help.

## Commands & Flags

### `mirage scan [path] [options]`
Scan a client project and print discovered routes, models, and GraphQL operations.
- `path` — Project directory or file to scan (default: `.`).
- `--config <PATH>` — Path to `mirage.json` config file.
- `--prefix <PREFIX>` — Path prefix to prepend to discovered routes (e.g. `/api`).
- `--json` — Emit scan results as JSON.

### `mirage spin [path] [options]`
Scan a project and launch the stateful local mock server (blocks until stopped).
- `path` — Project directory or file to scan (default: `.`).
- `--host <HOST>` — Bind host (default: `127.0.0.1`).
- `--port <INT>` — Bind port (default: `8080`).
- `--seed <INT>` — Deterministic RNG seed (default: `42`).
- `--count <INT>` — Initial seeded records per collection (default: `5`).
- `--delay <MS>` — Simulated response latency in milliseconds.
- `--error-rate <FLOAT>` — Simulated transient HTTP 503 error rate (`0.0` to `1.0`).
- `--no-cors` — Disable automatic CORS headers.
- `--require-auth` — Require `Authorization` or `X-API-Key` header.
- `--auth-token <TOKEN>` — Specific expected Bearer token or API key.
- `--prefix <PREFIX>` — Optional path prefix for discovered routes.
- `--config <PATH>` — Path to `mirage.json` config file.
- `--state-file <PATH>` — Load initial server state from a JSON snapshot.
- `--save-state <PATH>` — Save final state snapshot to JSON on shutdown.
- `--quiet` — Suppress startup and request logs.

### `mirage export [path] [options]`
Export an OpenAPI 3.1 spec, deterministic seed JSON, or Markdown API docs.
- `path` — Project directory or file to scan (default: `.`).
- `--format {openapi,seed,markdown}` — Output format (default: `openapi`).
- `--out <PATH>` — Write output to file instead of stdout.
- `--seed <INT>` — Seed for `seed` format.
- `--count <INT>` — Records per collection for `seed` format.
- `--prefix <PREFIX>` — Optional path prefix.
- `--config <PATH>` — Path to `mirage.json` config file.

### `mirage init [path] [--force]`
Create a starter `mirage.json` configuration file (`--force` overwrites an existing file).

### `mirage ecosystems [--json]`
List all supported client ecosystems and schema formats.

### `mirage demo [--json]`
Run a self-contained local demo showing scan + stateful CRUD.

## Exit Codes & Agent Rules
- Run `mirage scan <path> --json` first to verify discovered routes before launching `spin`.
- `mirage spin` is long-running—launch it in a background process with `--quiet`, fixed `--port`, and fixed `--seed` for reproducible tests, then terminate it when done.
- Exit codes: `0` = success, `1` = runtime/config error, `2` = CLI argument error.
