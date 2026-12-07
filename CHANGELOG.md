Changelog
1.0.0 (2026-12-07)
* Initial release of mirage.
* Zero-dependency Python 3.11+ package with pip / pipx installation and python -m mirage support.
* Comment-aware, balanced-block static endpoint and schema scanners across 13 client ecosystems (JS/TS, React/TanStack Query/RTK Query, Vue/Svelte/Astro, HTMX/HTML/Blade, Dart/Flutter, Swift, Kotlin/Java/OkHttp/Retrofit/Ktor, C#/.NET classes & positional records, Python, Go, Rust, GraphQL, OpenAPI/Swagger JSON & YAML).
* Deterministic, token-aware mock data synthesizer and thread-safe stateful in-memory CRUD store with multi-value filtering, leaf-value search, type-aware sorting, pagination, duplicate-ID conflict detection, deep-merge PATCH, and JSON snapshots.
* Multi-threaded HTTP and GraphQL (GET/POST) mock server with dynamic CORS, constant-time auth, localhost-protected admin endpoints, form-urlencoded and chunked body parsing, latency/chaos flags, mirage.json route overrides, and /__mirage/* admin endpoints.
* CLI commands: scan, spin, export (OpenAPI 3.1, seed JSON, full Markdown), init, ecosystems, and demo.