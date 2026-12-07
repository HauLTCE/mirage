# mirage

**Point it at your frontend or mobile code. Get a working, stateful mock backend on localhost.**

[![PyPI](https://img.shields.io/pypi/v/mirage-dev)](https://pypi.org/project/mirage-dev/)
[![Python](https://img.shields.io/pypi/pyversions/mirage-dev)](https://pypi.org/project/mirage-dev/)
[![License: MIT](https://img.shields.io/github/license/HauLTCE/mirage)](LICENSE)

Building a client while the backend is still in progress usually means waiting on unfinished endpoints, or littering your codebase with hardcoded fake JSON you have to rip out later.

`mirage` scans the client code you already wrote, finds every HTTP call, GraphQL operation, and data model your app expects, and spins up a local server that behaves like the real thing. `POST` an item and the next `GET` returns it. CORS, pagination, filtering, and sorting work out of the box, and the data matches your field names and types.

- **No mock definitions to write.** Endpoints and models come from your code.
- **Zero runtime dependencies.** Pure Python 3.11+ standard library.
- **13 ecosystems.** JS/TS, Flutter, Swift, Kotlin/Java, C#, Python, Go, Rust, GraphQL, OpenAPI, and more.

## Quick start

Requires Python 3.11 or newer.

```bash
pipx install mirage-dev
# or
pip install mirage-dev
```

```bash
# Try it with a built-in demo (scan + live CRUD)
mirage demo

# Mock the backend for your own app
mirage spin ./my-frontend-app --port 8080
```

Then point your app's base URL at `http://127.0.0.1:8080`.

## Example

```bash
mirage spin ./my-react-app --port 8080 --seed 42 --count 3
```

```text
mirage v1.0.0 listening on http://127.0.0.1:8080
  Scanned 14 files -> 5 REST endpoints, 2 models, 1 GraphQL ops
  Admin: http://127.0.0.1:8080/__mirage/routes | http://127.0.0.1:8080/__mirage/state | http://127.0.0.1:8080/__mirage/openapi.json
  Press Ctrl+C to stop.

  GET     /api/products                              -> 200 (0.8ms)
  POST    /api/products                              -> 201 (0.5ms)
  GET     /api/products/4                            -> 200 (0.4ms)
```

## How it works

1. **Scan.** `mirage` walks your project and finds HTTP calls (`fetch`, `axios`, `Retrofit`, `Alamofire`, `dio`, ...), GraphQL operations, and OpenAPI specs.
2. **Infer.** It reads your types (TypeScript interfaces, Zod, Dart classes, Swift `Codable`, Kotlin data classes, Pydantic, Go and Rust structs, ...) to work out what each response should look like.
3. **Serve.** It starts an in-memory server with realistic, field-aware data. Writes persist for the life of the process, so your app can create, edit, and delete things like it would against a real API.

## Supported ecosystems

&lt;details&gt;
&lt;summary&gt;Show the full matrix (or run &lt;code&gt;mirage ecosystems&lt;/code&gt;)&lt;/summary&gt;

| Ecosystem | HTTP clients / sources detected | Models / schemas parsed |
| --- | --- | --- |
| JavaScript / TypeScript | `fetch`, `axios`, `ky`, `ofetch`, `superagent`, `$.ajax`, Angular `HttpClient`, TanStack Query, RTK Query, SWR | TS interfaces and types, Zod |
| React / Next.js | Same as JS/TS | Same as JS/TS |
| Vue / Nuxt / Svelte / Astro | Same as JS/TS | Same as JS/TS |
| HTMX / HTML forms | `.html`, `.blade.php`, `.jinja`, `.ejs`, `.hbs`, `.cshtml` | n/a |
| Dart / Flutter | `dio`, `http` | Dart classes |
| Swift | `Alamofire`, `URLSession` | `Codable` structs |
| Kotlin / Java | `Retrofit`, `Ktor`, `OkHttp` | Kotlin data classes, Java records and POJOs |
| C# | `HttpClient`, `Refit` | Classes, positional and brace records |
| Python | `requests`, `httpx`, `aiohttp` | Pydantic, dataclasses, `TypedDict` |
| Go | `net/http` | Structs (honors `json:"-"` and `omitempty`) |
| Rust | `reqwest` | Structs (honors `serde(rename)`) |
| GraphQL | `.graphql`, `.gql`, inline `gql` | Operations and selection sets |
| OpenAPI / Swagger | JSON and YAML | Components (`allOf`, `oneOf`, 3.1 nullable type arrays) |

&lt;/details&gt;

## CLI

Every command that takes a `path` defaults to the current directory. `mirage --version` prints the version, and `python -m mirage` works as an alternative to `mirage`.

| Command | What it does |
| --- | --- |
| `mirage demo` | Runs a self-contained local demo (scan + live CRUD). |
| `mirage scan [path]` | Lists every endpoint, model, and GraphQL operation detected. |
| `mirage spin [path]` | Launches the stateful mock server. |
| `mirage export [path]` | Exports an OpenAPI 3.1 spec, Markdown docs, or a seed snapshot. |
| `mirage init [path]` | Creates a starter `mirage.json` for custom overrides. |
| `mirage ecosystems` | Prints the supported clients and schema parsers. |

### `mirage scan`

| Flag | Description |
| --- | --- |
| `--json` | Output scan results as JSON. |
| `--prefix PREFIX` | Prepend a path prefix to every discovered route. |
| `--config CONFIG` | Path to a `mirage.json` config file. |

### `mirage spin`

| Flag | Default | Description |
| --- | --- | --- |
| `--host HOST` | `127.0.0.1` | Host to bind. |
| `--port PORT` | `8080` | Port to bind. |
| `--seed SEED` | `42` | Deterministic RNG seed, so you get the same data every run. |
| `--count COUNT` | `5` | Initial seeded records per collection. |
| `--delay DELAY` | off | Simulated response latency in milliseconds. |
| `--error-rate RATE` | off | Simulated transient `503` error rate, from `0.0` to `1.0`. |
| `--no-cors` | CORS on | Disable the automatic CORS headers. |
| `--require-auth` | off | Require an `Authorization` or `X-API-Key` header. |
| `--auth-token TOKEN` | any | Specific Bearer token or API key to accept (implies `--require-auth`). |
| `--prefix PREFIX` | none | Prepend a path prefix to every discovered route. |
| `--config CONFIG` | none | Path to a `mirage.json` config file. |
| `--state-file FILE` | none | Load initial state from a JSON snapshot. |
| `--save-state FILE` | none | Save the final state to a JSON snapshot on shutdown. |
| `--quiet` | off | Suppress request and startup logs. |

### `mirage export`

| Flag | Default | Description |
| --- | --- | --- |
| `--format {openapi,seed,markdown}` | `openapi` | Output format. |
| `--out FILE` | stdout | Write to a file instead of stdout. |
| `--seed SEED` | config / `42` | Seed for the `seed` format. |
| `--count COUNT` | config / `5` | Records per collection for the `seed` format. |
| `--prefix PREFIX` | none | Prepend a path prefix to every route. |
| `--config CONFIG` | none | Path to a `mirage.json` config file. |

```bash
mirage export ./my-frontend-app --format openapi  --out openapi.json
mirage export ./my-frontend-app --format markdown --out API.md
mirage export ./my-frontend-app --format seed     --out seed.json
```

OpenAPI output includes nullable types, `requestBody`, route overrides, and GraphQL. Markdown docs cover endpoints, models, and GraphQL operations.

### `mirage init`

| Flag | Description |
| --- | --- |
| `--force` | Overwrite an existing `mirage.json`. |

### `mirage demo` and `mirage ecosystems`

Both accept `--json` to print machine-readable output.

## Server features

**REST.** Full in-memory `GET`, `HEAD`, `POST`, `PUT`, `PATCH`, and `DELETE` with JSON, form-urlencoded, and chunked bodies. Nested resources are scoped to their parent. CORS is automatic.

**GraphQL.** `GET` and `POST` with nested selection sets and aliases.

**Querying collections:**

| Feature | Example |
| --- | --- |
| Filter (exact, multi-value) | `?status=paid&status=pending` |
| Search (leaf values) | `?q=keyboard` |
| Sort (type-aware, `null` last) | `?sort=-price` or `?sort=price&order=desc` |
| Paginate | `?page=2&limit=10` or `?offset=10&limit=10` |

Responses include an `X-Total-Count` header.

**Testing helpers:**

```bash
mirage spin ./app --auth-token my-secret                # simulated auth (implies --require-auth)
mirage spin ./app --delay 250 --error-rate 0.2          # latency and random 503s
mirage spin ./app --save-state state.json               # save state on exit
mirage spin ./app --state-file state.json               # load state on start
mirage spin ./app --seed 42 --count 3                   # deterministic data
```

**Admin endpoints** under `/__mirage/`: `/__mirage/health`, `/__mirage/routes`, `/__mirage/state`, `/__mirage/openapi.json`, and `POST /__mirage/reset` to wipe state at runtime.

## Python API

Use it inside tests or scripts:

```python
from mirage import create_server, scan

result = scan("./my-react-app")
print(len(result.endpoints), list(result.models.keys()))

with create_server("./my-react-app", port=0, seed=42, quiet=True) as server:
    print("Mock API running at:", server.url)
```

## Configuration

Run `mirage init` to generate an optional `mirage.json`. It supports `host`, `port`, `seed`, `initial_count`, `delay_ms`, `error_rate`, `cors`, `cors_origin`, `require_auth`, `auth_token`, `base_prefix`, `graphql_endpoint`, `ignore_dirs`, custom `seed_data`, and fixed route overrides under `routes`.

## Limitations

- **Scanning is static.** `mirage` reads your source, it doesn't run it, so URLs assembled entirely at runtime may not be discovered. Add those with route overrides in `mirage.json`.
- **State is in-memory by default.** It resets when the server stops unless you use `--save-state` / `--state-file`.
- **Data is synthesized.** It's shaped by your types and field names, not by your real business rules.
- **Auth is simulated.** It's for exercising login and error flows, not for security testing.

## When to use something else

| If you... | Consider |
| --- | --- |
| Want to hand-write fixtures or a `db.json` | json-server |
| Want to intercept requests inside the browser or in tests | MSW |
| Prefer a GUI for designing mock APIs | Mockoon |
| Already have a hand-maintained OpenAPI spec | Prism |

`mirage` is for the case where you have a client and no spec, and don't want to write one just to get unblocked.

## Development

```bash
git clone https://github.com/HauLTCE/mirage.git
cd mirage
pip install -e .
python3 -m unittest discover -s tests -p "test_*.py" -v
```

## Support

If `mirage` saved you from waiting on unfinished endpoints and you want to help keep the next update rolling, you can support the project here: [https://paypal.me/HauLTCE](https://www.google.com/search?q=https%3A%2F%2Fpaypal.me%2FHauLTCE)

## License

Released under the [MIT License](https://www.google.com/search?q=LICENSE). Free to use, modify, and integrate in personal or commercial projects.
