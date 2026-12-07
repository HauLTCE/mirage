# mirage

Building a frontend or mobile app while the backend is still in progress usually means choosing between two bad options: waiting on unfinished endpoints, or littering your codebase with hardcoded fake JSON that you have to rip out later.

`mirage` scans your existing client code, discovers every HTTP call, GraphQL operation, and data model your app expects, and spins up a working, stateful local backend server on `localhost`. Creating an item with `POST` persists it in memory so the next `GET` actually returns it, complete with CORS, pagination, filtering, sorting, and realistic field-aware data.

## Get started

`mirage` requires Python 3.11 or newer and runs with zero third-party runtime dependencies.

```bash
pipx install mirage-api
# or
pip install mirage-api
```

For local development from a clone:

```bash
git clone https://github.com/HauLTCE/mirage.git
cd mirage
pip install -e .
```

Basic workflow:

```bash
# Run a self-contained local demo (scan + live CRUD)
mirage demo

# Inspect all endpoints, models, and GraphQL ops detected in your app
mirage scan ./my-frontend-app

# Launch the stateful mock server on port 8080
mirage spin ./my-frontend-app --port 8080

# Export an OpenAPI 3.1 spec, Markdown docs, or deterministic seed snapshot
mirage export ./my-frontend-app --format openapi --out openapi.json
mirage export ./my-frontend-app --format markdown --out API.md
mirage export ./my-frontend-app --format seed --out seed.json

# Create an optional mirage.json for custom route overrides
mirage init ./my-frontend-app
```

## What's in 1.0.0

- **Zero-dependency `pip` / `pipx` install**: built entirely on the Python 3.11+ standard library, with both the `mirage` CLI and `python -m mirage` support.
- **13 client ecosystems and schema formats**: scans JavaScript/TypeScript (`fetch`, `axios`, `ky`, `ofetch`, `superagent`, `$.ajax`, Angular `HttpClient`, TanStack Query, RTK Query, SWR), React/Next.js, Vue/Nuxt/Svelte/Astro, HTMX/HTML forms (`.html`, `.blade.php`, `.jinja`, `.ejs`, `.hbs`, `.cshtml`), Dart/Flutter (`dio`, `http`), Swift (`Alamofire`, `URLSession`), Kotlin/Java (`Retrofit`, `Ktor`, `OkHttp`), C# (`HttpClient`, `Refit`), Python (`requests`, `httpx`, `aiohttp`), Go (`net/http`), Rust (`reqwest`), GraphQL (`.graphql`, `.gql`, inline `gql`), and OpenAPI/Swagger (JSON & YAML).
- **Field-aware data synthesis**: infers schemas from TypeScript interfaces/types, Zod schemas, Dart classes, Swift `Codable` structs, Kotlin data classes, Java records/POJOs, C# classes & positional/brace records, Pydantic/dataclasses/TypedDict, Go structs (honoring `json:"-"` and `omitempty`), Rust structs (honoring `serde(rename)`), and OpenAPI components (`allOf`, `oneOf`, 3.1 nullable type arrays).
- **Stateful local HTTP + GraphQL server**: supports full in-memory `GET`/`HEAD`/`POST`/`PUT`/`PATCH`/`DELETE` persistence (JSON, form-urlencoded, and chunked bodies), nested resource scoping, automatic CORS, `?page=`/`?limit=`/`?offset=` pagination, type-aware `?sort=` sorting, `?q=` leaf-value search, simulated auth (`--require-auth`, `--auth-token`), latency/chaos flags (`--delay`, `--error-rate`), `GET`/`POST` GraphQL with nested selection sets and aliases, and `/__mirage/*` admin endpoints (`/health`, `/routes`, `/state`, `/reset`, `/openapi.json`).
- **One-command exports**: generate OpenAPI 3.1 JSON (with nullable types, `requestBody`, overrides, and GraphQL), full Markdown docs (endpoints, models, and GraphQL ops), or reusable seed snapshots directly from your client code.

## Example

Pointing `mirage` at a TypeScript project with `Product` interfaces and `axios`/`fetch` calls boots a stateful API immediately:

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

Or use the Python API directly inside tests or scripts:

```python
from mirage import create_server, scan

result = scan("./my-react-app")
print(len(result.endpoints), list(result.models.keys()))

with create_server("./my-react-app", port=0, seed=42, quiet=True) as server:
    print("Mock API running at:", server.url)
```

## Compatibility and advanced use

- **Supported ecosystems**: run `mirage ecosystems` to print the full matrix of supported HTTP clients and model/schema parsers across web, mobile, and backend languages.
- **Query features**: collection `GET` endpoints support exact and multi-value field filters (`?status=paid&status=pending`), leaf-value full-text search (`?q=keyboard`), type-aware sorting (`?sort=-price` or `?sort=price&order=desc`, always placing `null` last), and pagination (`?page=2&limit=10` or `?offset=10&limit=10`) with an `X-Total-Count` response header.
- **Auth & chaos testing**: test error states and login flows with `--require-auth`, `--auth-token my-secret`, `--delay 250`, and `--error-rate 0.2`.
- **State snapshots**: persist and reload local server state across runs with `--save-state state.json` and `--state-file state.json`, or reset state at runtime via `POST /__mirage/reset`.
- **Optional `mirage.json`**: run `mirage init` to configure default `host`, `port`, `seed`, `base_prefix`, auth rules, custom `seed_data`, and fixed route overrides (`routes`).
- **Running tests**:

```bash
python3 -m unittest discover -s tests -p "test_*.py" -v
```

## Keep the next update rolling

If `mirage` saved you from waiting on unfinished endpoints and you want to help keep the next update rolling, you can support the project here:

[https://paypal.me/HauLTCE](https://paypal.me/HauLTCE)

## License

`mirage` is released under the [MIT License](LICENSE) — free to use, modify, and integrate in personal or commercial projects.
