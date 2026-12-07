"""Mobile client extractors: Dart/Flutter, Swift/iOS, Kotlin & Java (Retrofit/Ktor/OkHttp)."""

from __future__ import annotations

import re

from ..models import EndpointSpec, FieldSpec, ModelSpec
from .common import (
    VALID_HTTP_METHODS,
    extract_balanced,
    infer_collection_name,
    line_number_at,
    normalize_type_name,
    normalize_url_to_path,
    strip_comments,
)

# --- Dart / Flutter ---
_DART_CALL_RE = re.compile(
    r"\b(?:dio|client|http|apiClient|_dio|_client)\s*\.\s*(get|post|put|patch|delete)\s*(?:<\s*([^>\n]+(?:<[^>\n]+>)?)\s*>)?\s*\(\s*(?:Uri\.parse\s*\(\s*)?([\"'])([^\"'\n]+)\3",
    re.IGNORECASE,
)
_DART_CLASS_START_RE = re.compile(
    r"\bclass\s+([A-Z][A-Za-z0-9_]*)(?:<[^>{}\n]+>)?\s*(?:extends[^{\n]+)?(?:with[^{\n]+)?(?:implements[^{\n]+)?\{",
    re.MULTILINE,
)

# --- Swift / iOS ---
_SWIFT_ALAMOFIRE_RE = re.compile(
    r"\bAF\.request\s*\(\s*\"([^\"]+)\"(?:[^)]{0,250}?method\s*:\s*\.([a-zA-Z]+))?",
    re.MULTILINE,
)
_SWIFT_URL_RE = re.compile(
    r"\bURL\s*\(\s*string\s*:\s*\"([^\"]+)\"\s*\)",
)
_SWIFT_NETWORK_CTX_RE = re.compile(r"\b(?:URLRequest|URLSession|dataTask|data\(from:|data\(for:|httpMethod)\b")
_SWIFT_STRUCT_START_RE = re.compile(
    r"\bstruct\s+([A-Z][A-Za-z0-9_]*)(?:<[^>{}\n]+>)?\s*:\s*[^{\n]*\b(?:Codable|Decodable|Encodable|Identifiable)\b[^{\n]*\{",
    re.MULTILINE,
)

# --- Kotlin / Java (Retrofit / Ktor / OkHttp) ---
_RETROFIT_RE = re.compile(
    r"@(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s*\(\s*(?:value\s*=\s*)?\"([^\"]+)\"\s*\)"
    r"(?:\s*(?:@[A-Za-z0-9_]+(?:\([^)]*\))?\s*)*"
    r"(?:(?:suspend|public|private|protected|abstract)\s+)*"
    r"(?:fun\s+[A-Za-z0-9_]+\s*\([^)]*\)\s*(?::\s*([^\n{=]+))?|"
    r"([A-Za-z0-9_<>,\s?]+?)\s+[a-z][A-Za-z0-9_]*\s*\([^)]*\)))?",
    re.MULTILINE,
)
_KTOR_RE = re.compile(
    r"\b(?:client|httpClient)\s*\.\s*(get|post|put|patch|delete|request)\s*\(\s*\"([^\"]+)\"",
    re.IGNORECASE,
)
_OKHTTP_URL_RE = re.compile(
    r"\bRequest\.Builder\s*\(\s*\)(?:[\s\S]{0,200}?)\.url\s*\(\s*\"([^\"]+)\"\s*\)",
    re.MULTILINE,
)
_KOTLIN_DATA_CLASS_START_RE = re.compile(
    r"\bdata\s+class\s+([A-Z][A-Za-z0-9_]*)(?:<[^>(\n]+>)?\s*\(",
    re.MULTILINE,
)
_JAVA_RECORD_START_RE = re.compile(
    r"\b(?:public\s+)?record\s+([A-Z][A-Za-z0-9_]*)(?:<[^>(\n]+>)?\s*\(",
    re.MULTILINE,
)
_JAVA_CLASS_START_RE = re.compile(
    r"\b(?:public\s+)?(?:final\s+)?class\s+([A-Z][A-Za-z0-9_]*)(?:<[^>{}\n]+>)?\s*(?:extends[^{\n]+)?(?:implements[^{\n]+)?\{",
    re.MULTILINE,
)


def extract_dart(text: str, source_file: str) -> tuple[list[EndpointSpec], dict[str, ModelSpec]]:
    """Extract Flutter/Dart endpoints and model classes."""
    cleaned = strip_comments(text, style="c")
    endpoints: list[EndpointSpec] = []
    models: dict[str, ModelSpec] = {}

    for m in _DART_CALL_RE.finditer(cleaned):
        method = m.group(1).upper()
        generic = m.group(2)
        raw_url = m.group(4)
        norm_path, path_params, query_params = normalize_url_to_path(raw_url, allow_bare_segment=True)
        if not norm_path:
            continue
        collection, is_item = infer_collection_name(norm_path)
        resp_model = None
        is_col = method == "GET" and not is_item
        if generic:
            ir_t, _, ref = normalize_type_name(generic)
            resp_model = ref
            if ir_t == "array":
                is_col = True
        endpoints.append(
            EndpointSpec(
                method=method,
                path=norm_path,
                collection=collection,
                is_collection=is_col,
                is_item=is_item,
                path_params=path_params,
                query_params=query_params,
                response_model=resp_model,
                status_code=201 if method == "POST" else (204 if method == "DELETE" else 200),
                source_file=source_file,
                line_number=line_number_at(cleaned, m.start()),
                ecosystem="dart-flutter",
            )
        )

    for m in _DART_CLASS_START_RE.finditer(cleaned):
        name = m.group(1)
        body, _ = extract_balanced(cleaned, m.end() - 1, "{", "}", max_len=12000)
        if not body:
            continue
        fields: dict[str, FieldSpec] = {}
        depth = 0
        for line in body.splitlines():
            s = line.strip()
            if not s:
                continue
            if depth > 0:
                depth += s.count("{") - s.count("}")
                continue
            if "{" in s:
                depth += s.count("{") - s.count("}")
                continue
            fm = re.match(
                r"^(?:final\s+|late\s+final\s+|late\s+)?([A-Za-z_][A-Za-z0-9_<>,\s]*\??)\s+([a-z_][A-Za-z0-9_]*)\s*(?:=[^;]+)?;$",
                s,
            )
            if not fm:
                continue
            raw_t, fname = fm.group(1).strip(), fm.group(2)
            if raw_t in {"return", "const", "static", "void", "factory", "get", "set"}:
                continue
            ir_t, items_t, ref = normalize_type_name(raw_t)
            fields[fname] = FieldSpec(
                name=fname,
                field_type=ir_t,
                nullable=raw_t.endswith("?"),
                items_type=items_t,
                ref_model=ref,
            )
        if fields:
            models[name] = ModelSpec(name=name, fields=fields, source_file=source_file, language="dart")

    return endpoints, models


def extract_swift(text: str, source_file: str) -> tuple[list[EndpointSpec], dict[str, ModelSpec]]:
    """Extract Swift/iOS endpoints and Codable structs."""
    cleaned = strip_comments(text, style="c")
    endpoints: list[EndpointSpec] = []
    models: dict[str, ModelSpec] = {}
    seen_lines: set[int] = set()

    for m in _SWIFT_ALAMOFIRE_RE.finditer(cleaned):
        raw_url = m.group(1)
        method = (m.group(2) or "GET").upper()
        if method not in VALID_HTTP_METHODS:
            method = "GET"
        norm_path, path_params, query_params = normalize_url_to_path(raw_url)
        if not norm_path:
            continue
        lno = line_number_at(cleaned, m.start())
        seen_lines.add(lno)
        collection, is_item = infer_collection_name(norm_path)
        endpoints.append(
            EndpointSpec(
                method=method,
                path=norm_path,
                collection=collection,
                is_collection=(method == "GET" and not is_item),
                is_item=is_item,
                path_params=path_params,
                query_params=query_params,
                status_code=201 if method == "POST" else (204 if method == "DELETE" else 200),
                source_file=source_file,
                line_number=lno,
                ecosystem="swift",
            )
        )

    for m in _SWIFT_URL_RE.finditer(cleaned):
        lno = line_number_at(cleaned, m.start())
        if lno in seen_lines:
            continue
        # Only treat URL(string:) as an API call when networking context is on the same line or immediately following lines (same function)
        line_start = cleaned.rfind("\n", 0, m.start()) + 1
        after_slice = cleaned[m.end() : m.end() + 200]
        next_func = re.search(r"\bfunc\b", after_slice)
        if next_func:
            after_slice = after_slice[: next_func.start()]
        ctx_window = cleaned[line_start : m.end()] + after_slice
        if not _SWIFT_NETWORK_CTX_RE.search(ctx_window):
            continue
        raw_url = m.group(1)
        norm_path, path_params, query_params = normalize_url_to_path(raw_url)
        if not norm_path:
            continue
        mm = re.search(r"httpMethod\s*=\s*\"([A-Za-z]+)\"", ctx_window)
        method = mm.group(1).upper() if mm and mm.group(1).upper() in VALID_HTTP_METHODS else "GET"
        collection, is_item = infer_collection_name(norm_path)
        endpoints.append(
            EndpointSpec(
                method=method,
                path=norm_path,
                collection=collection,
                is_collection=(method == "GET" and not is_item),
                is_item=is_item,
                path_params=path_params,
                query_params=query_params,
                status_code=201 if method == "POST" else (204 if method == "DELETE" else 200),
                source_file=source_file,
                line_number=lno,
                ecosystem="swift",
            )
        )

    for m in _SWIFT_STRUCT_START_RE.finditer(cleaned):
        name = m.group(1)
        body, _ = extract_balanced(cleaned, m.end() - 1, "{", "}", max_len=12000)
        if not body:
            continue
        fields: dict[str, FieldSpec] = {}
        depth = 0
        for line in body.splitlines():
            s = line.strip()
            if not s:
                continue
            if depth > 0:
                depth += s.count("{") - s.count("}")
                continue
            if s.startswith(("enum ", "func ", "init", "static ", "struct ", "class ")):
                depth += s.count("{") - s.count("}")
                continue
            fm = re.match(r"^(?:public\s+|private\s+|internal\s+)?(?:let|var)\s+([a-zA-Z_][A-Za-z0-9_]*)\s*:\s*([^={\n]+)", s)
            if not fm:
                depth += s.count("{") - s.count("}")
                continue
            # Skip computed properties (`var foo: String { ... }`)
            if "{" in s:
                depth += s.count("{") - s.count("}")
                continue
            fname, raw_t = fm.group(1), fm.group(2).strip()
            ir_t, items_t, ref = normalize_type_name(raw_t)
            fields[fname] = FieldSpec(
                name=fname,
                field_type=ir_t,
                nullable=raw_t.endswith("?"),
                items_type=items_t,
                ref_model=ref,
            )
        if fields:
            models[name] = ModelSpec(name=name, fields=fields, source_file=source_file, language="swift")

    return endpoints, models


def extract_kotlin_java(text: str, source_file: str) -> tuple[list[EndpointSpec], dict[str, ModelSpec]]:
    """Extract Kotlin/Java Retrofit, Ktor, and OkHttp endpoints plus Kotlin/Java models."""
    cleaned = strip_comments(text, style="c")
    endpoints: list[EndpointSpec] = []
    models: dict[str, ModelSpec] = {}
    eco = "kotlin" if source_file.lower().endswith((".kt", ".kts")) else "java"

    # 1. Retrofit annotations
    for m in _RETROFIT_RE.finditer(cleaned):
        method = m.group(1).upper()
        raw_url = m.group(2)
        ret_type = (m.group(3) or m.group(4) or "").strip() or None
        norm_path, path_params, query_params = normalize_url_to_path(raw_url, allow_bare_segment=True)
        if not norm_path:
            continue
        collection, is_item = infer_collection_name(norm_path)
        resp_model = None
        is_col = method == "GET" and not is_item
        if ret_type:
            ir_t, _, ref = normalize_type_name(ret_type)
            resp_model = ref
            if ir_t == "array":
                is_col = True
        endpoints.append(
            EndpointSpec(
                method=method,
                path=norm_path,
                collection=collection,
                is_collection=is_col,
                is_item=is_item,
                path_params=path_params,
                query_params=query_params,
                response_model=resp_model,
                status_code=201 if method == "POST" else (204 if method == "DELETE" else 200),
                source_file=source_file,
                line_number=line_number_at(cleaned, m.start()),
                ecosystem=eco,
            )
        )

    # 2. Ktor client calls
    for m in _KTOR_RE.finditer(cleaned):
        raw_method = m.group(1).upper()
        method = "GET" if raw_method == "REQUEST" else raw_method
        raw_url = m.group(2)
        norm_path, path_params, query_params = normalize_url_to_path(raw_url, allow_bare_segment=True)
        if not norm_path:
            continue
        collection, is_item = infer_collection_name(norm_path)
        endpoints.append(
            EndpointSpec(
                method=method,
                path=norm_path,
                collection=collection,
                is_collection=(method == "GET" and not is_item),
                is_item=is_item,
                path_params=path_params,
                query_params=query_params,
                status_code=201 if method == "POST" else (204 if method == "DELETE" else 200),
                source_file=source_file,
                line_number=line_number_at(cleaned, m.start()),
                ecosystem=eco,
            )
        )

    # 3. OkHttp Request.Builder().url("...")
    for m in _OKHTTP_URL_RE.finditer(cleaned):
        raw_url = m.group(1)
        norm_path, path_params, query_params = normalize_url_to_path(raw_url)
        if not norm_path:
            continue
        chain_window = cleaned[m.end() : m.end() + 250]
        mm = re.search(r"\.(post|put|patch|delete|head)\s*\(", chain_window, re.IGNORECASE)
        if mm:
            method = mm.group(1).upper()
        else:
            mm2 = re.search(r'\.method\s*\(\s*"([A-Za-z]+)"', chain_window)
            method = mm2.group(1).upper() if mm2 and mm2.group(1).upper() in VALID_HTTP_METHODS else "GET"
        collection, is_item = infer_collection_name(norm_path)
        endpoints.append(
            EndpointSpec(
                method=method,
                path=norm_path,
                collection=collection,
                is_collection=(method == "GET" and not is_item),
                is_item=is_item,
                path_params=path_params,
                query_params=query_params,
                status_code=201 if method == "POST" else (204 if method == "DELETE" else 200),
                source_file=source_file,
                line_number=line_number_at(cleaned, m.start()),
                ecosystem=eco,
            )
        )

    # 4. Kotlin data classes (balanced parentheses so default values like `= emptyList()` work)
    for m in _KOTLIN_DATA_CLASS_START_RE.finditer(cleaned):
        name = m.group(1)
        params, _ = extract_balanced(cleaned, m.end() - 1, "(", ")", max_len=4000)
        if not params:
            continue
        fields: dict[str, FieldSpec] = {}
        for fm in re.finditer(r"\b(?:val|var)\s+([a-zA-Z_][A-Za-z0-9_]*)\s*:\s*([^,=)\n]+)", params):
            fname, raw_t = fm.group(1), fm.group(2).strip()
            ir_t, items_t, ref = normalize_type_name(raw_t)
            fields[fname] = FieldSpec(
                name=fname,
                field_type=ir_t,
                nullable=raw_t.endswith("?"),
                items_type=items_t,
                ref_model=ref,
            )
        if fields:
            models[name] = ModelSpec(name=name, fields=fields, source_file=source_file, language="kotlin")

    # 5. Java records & POJO classes
    if eco == "java":
        for m in _JAVA_RECORD_START_RE.finditer(cleaned):
            name = m.group(1)
            params, _ = extract_balanced(cleaned, m.end() - 1, "(", ")", max_len=4000)
            if not params:
                continue
            fields = {}
            for part in params.split(","):
                pm = re.match(r"^\s*(?:@[A-Za-z0-9_]+(?:\([^)]*\))?\s*)*([A-Za-z_][A-Za-z0-9_<>,\s\[\]]*)\s+([a-z_][A-Za-z0-9_]*)\s*$", part)
                if not pm:
                    continue
                raw_t, fname = pm.group(1).strip(), pm.group(2)
                ir_t, items_t, ref = normalize_type_name(raw_t)
                fields[fname] = FieldSpec(name=fname, field_type=ir_t, items_type=items_t, ref_model=ref)
            if fields and name not in models:
                models[name] = ModelSpec(name=name, fields=fields, source_file=source_file, language="java")

        for m in _JAVA_CLASS_START_RE.finditer(cleaned):
            name = m.group(1)
            if name in models:
                continue
            body, _ = extract_balanced(cleaned, m.end() - 1, "{", "}", max_len=12000)
            if not body:
                continue
            fields = {}
            depth = 0
            for line in body.splitlines():
                s = line.strip()
                if not s:
                    continue
                if depth > 0:
                    depth += s.count("{") - s.count("}")
                    continue
                if "{" in s:
                    depth += s.count("{") - s.count("}")
                    continue
                fm = re.match(
                    r"^(?:private|protected|public)\s+(?:final\s+)?([A-Za-z_][A-Za-z0-9_<>,\s\[\]]*)\s+([a-z_][A-Za-z0-9_]*)\s*(?:=[^;]+)?;$",
                    s,
                )
                if not fm:
                    continue
                raw_t, fname = fm.group(1).strip(), fm.group(2)
                if raw_t in {"static", "void", "class"}:
                    continue
                ir_t, items_t, ref = normalize_type_name(raw_t)
                fields[fname] = FieldSpec(name=fname, field_type=ir_t, items_type=items_t, ref_model=ref)
            if fields:
                models[name] = ModelSpec(name=name, fields=fields, source_file=source_file, language="java")

    return endpoints, models
