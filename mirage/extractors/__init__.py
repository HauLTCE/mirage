"""Extractor registry mapping file extensions to language/framework scanners."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from ..models import EndpointSpec, ModelSpec
from .backend_clients import extract_csharp, extract_go, extract_python, extract_rust
from .graphql import extract_graphql
from .htmx import extract_htmx
from .js_ts import extract_js_ts
from .mobile import extract_dart, extract_kotlin_java, extract_swift
from .openapi import extract_openapi_json, extract_openapi_yaml

ExtractorFn = Callable[[str, str], tuple[list[EndpointSpec], dict[str, ModelSpec]]]

EXTENSION_EXTRACTORS: dict[str, ExtractorFn] = {
    # JS / TS / Frontend frameworks
    ".js": extract_js_ts,
    ".mjs": extract_js_ts,
    ".cjs": extract_js_ts,
    ".jsx": extract_js_ts,
    ".ts": extract_js_ts,
    ".tsx": extract_js_ts,
    ".vue": extract_js_ts,
    ".svelte": extract_js_ts,
    ".astro": extract_js_ts,
    # HTML / HTMX / Templates
    ".html": extract_htmx,
    ".htm": extract_htmx,
    ".jinja": extract_htmx,
    ".jinja2": extract_htmx,
    ".ejs": extract_htmx,
    ".hbs": extract_htmx,
    ".cshtml": extract_htmx,
    ".blade.php": extract_htmx,
    # Mobile
    ".dart": extract_dart,
    ".swift": extract_swift,
    ".kt": extract_kotlin_java,
    ".kts": extract_kotlin_java,
    ".java": extract_kotlin_java,
    # Backend / Desktop / CLI clients
    ".cs": extract_csharp,
    ".py": extract_python,
    ".go": extract_go,
    ".rs": extract_rust,
    # OpenAPI specs (JSON & YAML)
    ".json": extract_openapi_json,
    ".yaml": extract_openapi_yaml,
    ".yml": extract_openapi_yaml,
}

# Multi-part suffixes checked before single Path.suffix (e.g. .blade.php)
_MULTI_SUFFIX_EXTRACTORS: tuple[tuple[str, ExtractorFn], ...] = tuple(
    (ext, fn) for ext, fn in EXTENSION_EXTRACTORS.items() if ext.count(".") > 1
)


def get_extractor_for_path(path: Path) -> ExtractorFn | None:
    """Resolve the appropriate extractor for a file path, supporting multi-part extensions like .blade.php."""
    name_low = path.name.lower()
    for ext, fn in _MULTI_SUFFIX_EXTRACTORS:
        if name_low.endswith(ext):
            return fn
    return EXTENSION_EXTRACTORS.get(path.suffix.lower())


GRAPHQL_SCAN_EXTS = {
    ".graphql", ".gql", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".dart", ".swift", ".kt", ".py",
}

SUPPORTED_ECOSYSTEMS: list[dict[str, str]] = [
    {"name": "JavaScript / TypeScript", "clients": "fetch, axios, ky, ofetch, superagent, $.ajax, Angular HttpClient, TanStack Query, SWR", "schemas": "TS interface/type, Zod"},
    {"name": "React / Next.js", "clients": "fetch, axios, useSWR, TanStack Query, RTK Query", "schemas": "TSX interfaces, Zod"},
    {"name": "Vue / Nuxt / Svelte / Astro", "clients": "$fetch, useFetch, ofetch, fetch, axios", "schemas": "TS interfaces, Zod"},
    {"name": "HTMX / HTML Forms", "clients": "hx-get/post/put/patch/delete, data-hx-*, <form action> (.html/.blade.php/.jinja/.ejs)", "schemas": "Route & form inference"},
    {"name": "Dart / Flutter", "clients": "dio, http, Uri.parse", "schemas": "Dart model classes"},
    {"name": "Swift / iOS", "clients": "Alamofire (AF.request), URLSession / URLRequest", "schemas": "Codable / Decodable structs"},
    {"name": "Kotlin / Java / Android", "clients": "Retrofit (@GET/@POST/...), Ktor, OkHttp", "schemas": "Kotlin data classes, Java records & POJOs"},
    {"name": "C# / .NET / Blazor / MAUI", "clients": "HttpClient (*Async), Refit ([Get]/[Post]/...)", "schemas": "C# classes & positional/brace records"},
    {"name": "Python", "clients": "requests, httpx, aiohttp", "schemas": "Pydantic BaseModel, dataclasses, TypedDict"},
    {"name": "Go", "clients": "net/http (http.Get/Post/NewRequest)", "schemas": "Go structs with json tags"},
    {"name": "Rust", "clients": "reqwest (get/post/put/patch/delete)", "schemas": "Rust structs with serde rename"},
    {"name": "GraphQL", "clients": ".graphql, .gql, inline gql`` / gql()", "schemas": "Query, mutation & subscription selection sets"},
    {"name": "OpenAPI / Swagger", "clients": "OpenAPI 3.x & Swagger 2.0 JSON / YAML", "schemas": "components.schemas, allOf/oneOf, definitions"},
]

__all__ = [
    "EXTENSION_EXTRACTORS",
    "GRAPHQL_SCAN_EXTS",
    "SUPPORTED_ECOSYSTEMS",
    "extract_graphql",
    "get_extractor_for_path",
]
