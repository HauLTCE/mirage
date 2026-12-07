"""JavaScript / TypeScript / React / Vue / Svelte / Astro endpoint and schema extractor."""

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

# 1. fetch(url, { ... })
_FETCH_START_RE = re.compile(
    r"\bfetch\s*\(\s*([\"'`])([^\"'`\n]+)\1",
    re.MULTILINE,
)

# 2. client.<method>(url, ...) — known clients OR any <ident>.<method>(url) with URL-like first arg
_KNOWN_CLIENTS = (
    r"(?:axios|api|apiClient|client|http|httpClient|this\.http|this\.httpClient|"
    r"ky|superagent|got|request|\$fetch|ofetch|fetchClient)"
)
_CLIENT_METHOD_RE = re.compile(
    rf"\b(?:{_KNOWN_CLIENTS}|[A-Za-z_$][\w$]*(?:Api|Client|Http|Service|Fetcher))"
    r"\s*\.\s*(get|post|put|patch|delete|del|head|options)\s*(?:<\s*([^>\n]+(?:<[^>\n]+>)?)\s*>)?\s*\(\s*([\"'`])([^\"'`\n]+)\3",
    re.IGNORECASE,
)

# 3. axios({ ... }) / axios.request({ ... }) / $.ajax({ ... }) / ofetch({ ... })
_OBJ_CALL_START_RE = re.compile(
    r"\b(axios(?:\.request)?|\$\.ajax|jQuery\.ajax|ofetch|\$fetch|useFetch)\s*(?:<\s*([^>\n]+(?:<[^>\n]+>)?)\s*>)?\s*\(\s*\{",
    re.MULTILINE,
)

# 4. useFetch / useSWR / $fetch / ofetch direct URL calls
_HOOK_CALL_START_RE = re.compile(
    r"\b(?:useFetch|useSWR|useSWRImmutable|\$fetch|ofetch)\s*(?:<\s*([^>\n]+(?:<[^>\n]+>)?)\s*>)?\s*\(\s*([\"'`])([^\"'`\n]+)\2",
    re.MULTILINE,
)

# 5. RTK Query: builder.query<Resp, Arg>({ query: (...) => '/api/...' }) / builder.mutation(...)
_RTK_QUERY_START_RE = re.compile(
    r"\bbuilder\s*\.\s*(query|mutation)\s*(?:<\s*([^>\n]+(?:<[^>\n]+>)?)\s*>)?\s*\(\s*\{",
    re.MULTILINE,
)

# 6. TanStack Query: useQuery<Resp>({ queryKey: ..., queryFn: ... }) / useMutation
_TANSTACK_START_RE = re.compile(
    r"\b(useQuery|useMutation|useInfiniteQuery)\s*(?:<\s*([^>\n]+(?:<[^>\n]+>)?)\s*>)?\s*\(\s*\{",
    re.MULTILINE,
)

# 7. TypeScript interface / type object definitions (supports generics and intersections)
_TS_INTERFACE_START_RE = re.compile(
    r"(?:export\s+)?(?:interface|type)\s+([A-Z][A-Za-z0-9_]*)(?:\s*<[^>{}\n]+>)?\s*(?:extends\s+[^{=\n]+)?(?:=\s*(?:[A-Za-z0-9_<>,\s]+&\s*)?)?\{",
    re.MULTILINE,
)

# 8. Zod schema: const UserSchema = z.object({ ... })
_ZOD_START_RE = re.compile(
    r"(?:export\s+)?(?:const|let|var)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*z\.object\s*\(\s*\{",
    re.MULTILINE,
)

# Auth header hint
_AUTH_HINT_RE = re.compile(r"\b(?:Authorization|Bearer|x-api-key|api-key)\b", re.IGNORECASE)

# Method/URL inside options object (prefer `method:` over `type:` so fetch({ type: 'cors', method: 'POST' }) works)
_METHOD_KEY_RE = re.compile(r"\bmethod\s*:\s*[\"']([A-Za-z]+)[\"']", re.IGNORECASE)
_AJAX_TYPE_KEY_RE = re.compile(r"\btype\s*:\s*[\"']([A-Za-z]+)[\"']", re.IGNORECASE)
_URL_OPT_RE = re.compile(r"\burl\s*:\s*([\"'`])([^\"'`\n]+)\1")


def _extract_following_options(text: str, after_pos: int) -> str:
    """If the next argument after a comma is a `{ ... }` object literal, extract it with balanced braces."""
    # Look ahead up to 120 chars for a comma followed by `{` (skipping a possible body arg like `, data, { ... }`)
    window = text[after_pos : after_pos + 200]
    close_paren = window.find(")")
    brace_pos = window.find("{")
    if brace_pos == -1 or (close_paren != -1 and close_paren < brace_pos):
        return ""
    body, _ = extract_balanced(text, after_pos + brace_pos, "{", "}", max_len=4000)
    return body


def _extract_method_from_opts(opts: str, *, allow_ajax_type: bool = False) -> str:
    mm = _METHOD_KEY_RE.search(opts)
    if mm:
        cand = mm.group(1).upper()
        if cand in VALID_HTTP_METHODS:
            return cand
    if allow_ajax_type:
        tm = _AJAX_TYPE_KEY_RE.search(opts)
        if tm:
            cand = tm.group(1).upper()
            if cand in VALID_HTTP_METHODS:
                return cand
    return "GET"


def _extract_ts_models(text: str, source_file: str) -> dict[str, ModelSpec]:
    models: dict[str, ModelSpec] = {}

    for m in _TS_INTERFACE_START_RE.finditer(text):
        name = m.group(1)
        open_brace = m.end() - 1
        body, _ = extract_balanced(text, open_brace, "{", "}", max_len=8000)
        if not body:
            continue

        fields: dict[str, FieldSpec] = {}
        # Walk top-level statements inside the interface body (supporting single-line `;`-separated interfaces)
        depth = 0
        raw_stmts: list[str] = []
        for raw_line in body.splitlines():
            if "{" not in raw_line and "}" not in raw_line and ";" in raw_line:
                raw_stmts.extend(part for part in raw_line.split(";") if part.strip())
            else:
                raw_stmts.append(raw_line)
        for line in raw_stmts:
            stripped = line.strip()
            if not stripped:
                continue
            if depth > 0:
                depth += stripped.count("{") - stripped.count("}")
                continue

            clean = stripped.rstrip(";").rstrip(",")
            # Skip method signatures like `foo(x: number): string` or index signatures `[key: string]: any`
            if clean.startswith("[") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*\s*\(", clean):
                depth += stripped.count("{") - stripped.count("}")
                continue

            fm = re.match(r"^(?:readonly\s+)?([A-Za-z_][A-Za-z0-9_]*)(\??)\s*:\s*(.+)$", clean)
            if not fm:
                depth += stripped.count("{") - stripped.count("}")
                continue

            fname, opt, raw_t = fm.group(1), bool(fm.group(2)), fm.group(3).strip()
            # Skip arrow-function properties like `onClick: () => void`
            if "=>" in raw_t:
                depth += stripped.count("{") - stripped.count("}")
                continue

            if "{" in raw_t:
                # Inline nested object type -> treat as object and track brace depth
                depth += raw_t.count("{") - raw_t.count("}")
                fields[fname] = FieldSpec(
                    name=fname,
                    field_type="object",
                    optional=opt,
                    nullable="null" in raw_t,
                )
                continue

            # Handle string literal unions as enum: 'pending' | 'paid' | 'shipped'
            enum_vals = re.findall(r"[\"']([^\"']+)[\"']", raw_t) if "|" in raw_t else []
            non_null_parts = [p.strip() for p in raw_t.split("|") if p.strip() not in {"null", "undefined"}]
            if enum_vals and non_null_parts and all(p.startswith(("'", '"')) for p in non_null_parts):
                fields[fname] = FieldSpec(
                    name=fname,
                    field_type="string",
                    optional=opt,
                    nullable=bool(re.search(r"\bnull\b", raw_t)),
                    enum_values=enum_vals,
                )
            else:
                ir_t, items_t, ref = normalize_type_name(raw_t)
                fields[fname] = FieldSpec(
                    name=fname,
                    field_type=ir_t,
                    optional=opt,
                    nullable=bool(re.search(r"\bnull\b", raw_t)),
                    items_type=items_t,
                    ref_model=ref,
                )
        if fields:
            models[name] = ModelSpec(
                name=name,
                fields=fields,
                source_file=source_file,
                language="typescript",
            )

    for m in _ZOD_START_RE.finditer(text):
        raw_name = m.group(1)
        name = re.sub(r"Schema$", "", raw_name) or raw_name
        open_brace = m.end() - 1
        body, _ = extract_balanced(text, open_brace, "{", "}", max_len=8000)
        if not body:
            continue

        fields = {}
        # Parse top-level `field: z.xxx(...)...` entries respecting balanced parens/braces
        pos = 0
        while pos < len(body):
            fm = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*:\s*z\.([a-zA-Z]+)\s*\(", body[pos:])
            if not fm:
                break
            fname = fm.group(1)
            ztype = fm.group(2).lower()
            paren_pos = pos + fm.end() - 1
            zargs, close_paren = extract_balanced(body, paren_pos, "(", ")", max_len=4000)
            if close_paren == -1:
                pos = paren_pos + 1
                continue

            # Collect chained modifiers up to the next top-level comma or end
            chain_start = close_paren + 1
            c_idx = chain_start
            p_depth = 0
            b_depth = 0
            while c_idx < len(body):
                ch = body[c_idx]
                if ch == "(":
                    p_depth += 1
                elif ch == ")":
                    p_depth = max(0, p_depth - 1)
                elif ch == "{":
                    b_depth += 1
                elif ch == "}":
                    b_depth = max(0, b_depth - 1)
                elif ch == "," and p_depth == 0 and b_depth == 0:
                    break
                c_idx += 1
            zchain = body[chain_start:c_idx]
            pos = c_idx + 1

            optional = ".optional()" in zchain or ".default(" in zchain
            nullable = ".nullable()" in zchain or ".nullish()" in zchain
            if ztype == "string":
                ftype, items_t = "string", None
            elif ztype == "number":
                ftype = "integer" if ".int()" in zchain else "number"
                items_t = None
            elif ztype == "boolean":
                ftype, items_t = "boolean", None
            elif ztype == "array":
                ftype, items_t = "array", "string"
                if "z.number" in zargs:
                    items_t = "number"
                elif "z.boolean" in zargs:
                    items_t = "boolean"
                elif "z.object" in zargs:
                    items_t = "object"
            elif ztype == "enum":
                enum_vals = re.findall(r"[\"']([^\"']+)[\"']", zargs)
                fields[fname] = FieldSpec(
                    name=fname,
                    field_type="string",
                    optional=optional,
                    nullable=nullable,
                    enum_values=enum_vals,
                )
                continue
            else:
                ftype, items_t = "object", None
            fields[fname] = FieldSpec(
                name=fname,
                field_type=ftype,
                optional=optional,
                nullable=nullable,
                items_type=items_t,
            )

        if fields and name not in models:
            models[name] = ModelSpec(
                name=name,
                fields=fields,
                source_file=source_file,
                language="zod",
            )

    return models


def _build_endpoint(
    method: str,
    raw_url: str,
    source_file: str,
    line_no: int,
    ecosystem: str,
    generic_type: str | None = None,
    options_text: str = "",
    allow_bare_segment: bool = False,
) -> EndpointSpec | None:
    method_up = "DELETE" if method.upper() == "DEL" else method.upper()
    if method_up not in VALID_HTTP_METHODS:
        return None
    norm_path, path_params, query_params = normalize_url_to_path(
        raw_url, allow_bare_segment=allow_bare_segment
    )
    if not norm_path:
        return None

    collection, is_item = infer_collection_name(norm_path)
    response_model: str | None = None
    is_collection = method_up == "GET" and not is_item

    if generic_type:
        # For multi-arg generics like builder.query<User[], void>, take first arg
        first_generic = generic_type.split(",", 1)[0].strip()
        ir_t, _, ref = normalize_type_name(first_generic)
        if ref:
            response_model = ref
        if ir_t == "array":
            is_collection = True
        elif ir_t == "object" and ref:
            is_collection = False

    requires_auth = bool(_AUTH_HINT_RE.search(options_text))
    status_code = 201 if method_up == "POST" else (204 if method_up == "DELETE" else 200)

    return EndpointSpec(
        method=method_up,
        path=norm_path,
        collection=collection,
        is_collection=is_collection,
        is_item=is_item,
        path_params=path_params,
        query_params=query_params,
        response_model=response_model,
        requires_auth=requires_auth,
        status_code=status_code,
        source_file=source_file,
        line_number=line_no,
        ecosystem=ecosystem,
    )


def extract_js_ts(text: str, source_file: str) -> tuple[list[EndpointSpec], dict[str, ModelSpec]]:
    """Extract endpoints and TypeScript/Zod models from JS/TS/Vue/Svelte/Astro files."""
    cleaned = strip_comments(text, style="c")
    endpoints: list[EndpointSpec] = []
    models = _extract_ts_models(cleaned, source_file)

    ext = source_file.rsplit(".", 1)[-1].lower() if "." in source_file else "js"
    eco_map = {
        "ts": "typescript",
        "tsx": "react-ts",
        "jsx": "react",
        "vue": "vue",
        "svelte": "svelte",
        "astro": "astro",
    }
    ecosystem = eco_map.get(ext, "javascript")

    # 1. fetch(url, { ... })
    for m in _FETCH_START_RE.finditer(cleaned):
        raw_url = m.group(2)
        opts = _extract_following_options(cleaned, m.end())
        method = _extract_method_from_opts(opts, allow_ajax_type=False)
        ep = _build_endpoint(
            method,
            raw_url,
            source_file,
            line_number_at(cleaned, m.start()),
            ecosystem,
            options_text=opts,
        )
        if ep:
            endpoints.append(ep)

    # 2. client.<method>(url, ...)
    for m in _CLIENT_METHOD_RE.finditer(cleaned):
        method = m.group(1)
        generic = m.group(2)
        raw_url = m.group(4)
        opts = _extract_following_options(cleaned, m.end())
        ep = _build_endpoint(
            method,
            raw_url,
            source_file,
            line_number_at(cleaned, m.start()),
            ecosystem,
            generic_type=generic,
            options_text=opts,
            allow_bare_segment=True,
        )
        if ep:
            endpoints.append(ep)

    # 3. axios({ url, method }) / $.ajax({ url, type }) / ofetch({ ... })
    for m in _OBJ_CALL_START_RE.finditer(cleaned):
        callee = m.group(1)
        generic = m.group(2)
        body, _ = extract_balanced(cleaned, m.end() - 1, "{", "}", max_len=4000)
        if not body:
            continue
        um = _URL_OPT_RE.search(body)
        if not um:
            continue
        raw_url = um.group(2)
        allow_ajax_type = callee in {"$.ajax", "jQuery.ajax"}
        method = _extract_method_from_opts(body, allow_ajax_type=allow_ajax_type)
        ep = _build_endpoint(
            method,
            raw_url,
            source_file,
            line_number_at(cleaned, m.start()),
            ecosystem,
            generic_type=generic,
            options_text=body,
            allow_bare_segment=True,
        )
        if ep:
            endpoints.append(ep)

    # 4. useFetch / useSWR / $fetch / ofetch
    for m in _HOOK_CALL_START_RE.finditer(cleaned):
        generic = m.group(1)
        raw_url = m.group(3)
        opts = _extract_following_options(cleaned, m.end())
        method = _extract_method_from_opts(opts, allow_ajax_type=False)
        ep = _build_endpoint(
            method,
            raw_url,
            source_file,
            line_number_at(cleaned, m.start()),
            ecosystem,
            generic_type=generic,
            options_text=opts,
        )
        if ep:
            endpoints.append(ep)

    # 5. RTK Query: builder.query / builder.mutation
    for m in _RTK_QUERY_START_RE.finditer(cleaned):
        kind = m.group(1)
        generic = m.group(2)
        body, _ = extract_balanced(cleaned, m.end() - 1, "{", "}", max_len=4000)
        if not body:
            continue
        um = _URL_OPT_RE.search(body)
        if um:
            raw_url = um.group(2)
            method = _extract_method_from_opts(body, allow_ajax_type=False)
            if method == "GET" and kind == "mutation":
                method = "POST"
        else:
            # Arrow shorthand: query: (id) => `/api/users/${id}`
            qm = re.search(r"\bquery\s*:\s*(?:\([^)]*\)|[A-Za-z_]\w*)\s*=>\s*([\"'`])([^\"'`\n]+)\1", body)
            if not qm:
                continue
            raw_url = qm.group(2)
            method = "POST" if kind == "mutation" else "GET"
        ep = _build_endpoint(
            method,
            raw_url,
            source_file,
            line_number_at(cleaned, m.start()),
            ecosystem,
            generic_type=generic,
            options_text=body,
            allow_bare_segment=True,
        )
        if ep:
            endpoints.append(ep)

    # 6. TanStack Query: propagate generic type hint onto inner fetch/axios calls or string queryKey URLs
    for m in _TANSTACK_START_RE.finditer(cleaned):
        generic = m.group(2)
        body, _ = extract_balanced(cleaned, m.end() - 1, "{", "}", max_len=4000)
        if not body:
            continue
        # If queryKey is a URL path string (e.g. queryKey: ['/api/users']), synthesize if no inner call matched
        km = re.search(r"\bqueryKey\s*:\s*\[\s*([\"'`])(/[^\"'`\n]+)\1", body)
        if km:
            ep = _build_endpoint(
                "GET",
                km.group(2),
                source_file,
                line_number_at(cleaned, m.start()),
                ecosystem,
                generic_type=generic,
                options_text=body,
            )
            if ep:
                endpoints.append(ep)

    return endpoints, models
