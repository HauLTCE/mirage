"""Client extractors for C# (.NET), Python, Go, and Rust."""

from __future__ import annotations

import re

from ..models import EndpointSpec, FieldSpec, ModelSpec
from .common import (
    extract_balanced,
    infer_collection_name,
    line_number_at,
    normalize_type_name,
    normalize_url_to_path,
    strip_comments,
)

# --- C# / .NET ---
_CSHARP_HTTP_RE = re.compile(
    r"\b(?:httpClient|_httpClient|client|_http|[A-Za-z_]\w*Client)\s*\.\s*(Get|Post|Put|Patch|Delete)(?:FromJson|AsJson|String|Stream)?Async\s*(?:<\s*([^>\n]+(?:<[^>\n]+>)?)\s*>)?\s*\(\s*\$?\"([^\"]+)\"",
    re.IGNORECASE,
)
_CSHARP_REFIT_RE = re.compile(
    r"\[(Get|Post|Put|Patch|Delete)\s*\(\s*\"([^\"]+)\"\s*\)\]",
    re.IGNORECASE,
)
_CSHARP_MODEL_HEADER_RE = re.compile(
    r"\b(?:public|internal)?\s*(?:sealed\s+|partial\s+)?(?:class|record)\s+([A-Z][A-Za-z0-9_]*)(?:<[^>{}\n]+>)?\s*(?:\([^)]*\))?\s*(?::[^{\n]+)?\{",
)
_CSHARP_POS_RECORD_RE = re.compile(
    r"\b(?:public|internal)?\s*(?:sealed\s+)?record\s+(?:class\s+|struct\s+)?([A-Z][A-Za-z0-9_]*)(?:<[^>(\n]+>)?\s*\(",
)

# --- Python ---
_PY_HTTP_RE = re.compile(
    r"\b(?:requests|httpx|session|client|aiohttp|[a-z_]\w*(?:client|session))\s*\.\s*(get|post|put|patch|delete|head|options)\s*\(\s*f?([\"'])([^\"'\n]+)\2",
    re.IGNORECASE,
)
# Require either @dataclass OR inheritance from BaseModel / TypedDict / SQLModel / Struct / Schema
_PY_MODEL_RE = re.compile(
    r"(?:@dataclass(?:\([^)]*\))?\s*\n[ \t]*class\s+([A-Z][A-Za-z0-9_]*)(?:\([^)]*\))?|"
    r"class\s+([A-Z][A-Za-z0-9_]*)\s*\([^)]*\b(?:BaseModel|TypedDict|SQLModel|Struct|Schema)\b[^)]*\))"
    r"\s*:\s*\n((?:[ \t]+[^\n]+\n?){1,80})",
    re.MULTILINE,
)

# --- Go ---
_GO_HTTP_RE = re.compile(
    r"\bhttp\.(Get|Post|Head)\s*\(\s*(?:fmt\.Sprintf\s*\(\s*)?\"([^\"]+)\""
    r"|\bhttp\.NewRequest(?:WithContext)?\s*\([^\"']*\"(GET|POST|PUT|PATCH|DELETE)\"\s*,\s*(?:fmt\.Sprintf\s*\(\s*)?\"([^\"]+)\"",
)
_GO_STRUCT_START_RE = re.compile(
    r"\btype\s+([A-Z][A-Za-z0-9_]*)(?:\[[^\]\n]+\])?\s+struct\s*\{",
    re.MULTILINE,
)

# --- Rust ---
_RUST_REQWEST_RE = re.compile(
    r"\b(?:client|reqwest(?:::[A-Za-z0-9_]+(?:\([^)]*\))?)*|[a-z_]\w*client)\s*(?:\.|::)\s*(get|post|put|patch|delete)\s*\(\s*(?:format!\s*\(\s*)?\"([^\"]+)\"",
    re.IGNORECASE,
)
_RUST_STRUCT_START_RE = re.compile(
    r"\bstruct\s+([A-Z][A-Za-z0-9_]*)(?:<[^>{}\n]+>)?\s*\{",
    re.MULTILINE,
)


def extract_csharp(text: str, source_file: str) -> tuple[list[EndpointSpec], dict[str, ModelSpec]]:
    cleaned = strip_comments(text, style="c")
    endpoints: list[EndpointSpec] = []
    models: dict[str, ModelSpec] = {}

    for m in _CSHARP_HTTP_RE.finditer(cleaned):
        method = m.group(1).upper()
        generic = m.group(2)
        raw_url = m.group(3)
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
                ecosystem="csharp-dotnet",
            )
        )

    for m in _CSHARP_REFIT_RE.finditer(cleaned):
        method = m.group(1).upper()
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
                ecosystem="csharp-refit",
            )
        )

    # Positional C# records: `public record User(int Id, string Name);`
    for m in _CSHARP_POS_RECORD_RE.finditer(cleaned):
        name = m.group(1)
        params, _ = extract_balanced(cleaned, m.end() - 1, "(", ")", max_len=4000)
        if not params:
            continue
        fields: dict[str, FieldSpec] = {}
        for part in params.split(","):
            pm = re.match(r"^\s*(?:\[[^\]]+\]\s*)*([A-Za-z_][A-Za-z0-9_<>,\s\[\]]*\??)\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:=.*)?$", part)
            if not pm:
                continue
            raw_t, fname = pm.group(1).strip(), pm.group(2)
            json_name = fname[0].lower() + fname[1:] if len(fname) > 1 else fname.lower()
            ir_t, items_t, ref = normalize_type_name(raw_t)
            fields[json_name] = FieldSpec(
                name=json_name,
                field_type=ir_t,
                nullable=raw_t.endswith("?"),
                items_type=items_t,
                ref_model=ref,
            )
        if fields:
            models[name] = ModelSpec(name=name, fields=fields, source_file=source_file, language="csharp")

    # Brace-bodied C# classes & records
    for m in _CSHARP_MODEL_HEADER_RE.finditer(cleaned):
        name = m.group(1)
        body, _ = extract_balanced(cleaned, m.end() - 1, "{", "}", max_len=12000)
        if not body:
            continue
        fields = dict(models[name].fields) if name in models else {}
        for fm in re.finditer(
            r"\bpublic\s+(?:required\s+)?([A-Za-z_][A-Za-z0-9_<>,\s\[\]]*\??)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{\s*get;",
            body,
        ):
            raw_t, fname = fm.group(1).strip(), fm.group(2)
            json_name = fname[0].lower() + fname[1:] if len(fname) > 1 else fname.lower()
            ir_t, items_t, ref = normalize_type_name(raw_t)
            fields[json_name] = FieldSpec(
                name=json_name,
                field_type=ir_t,
                nullable=raw_t.endswith("?"),
                items_type=items_t,
                ref_model=ref,
            )
        if fields:
            models[name] = ModelSpec(name=name, fields=fields, source_file=source_file, language="csharp")

    return endpoints, models


def extract_python(text: str, source_file: str) -> tuple[list[EndpointSpec], dict[str, ModelSpec]]:
    cleaned = strip_comments(text, style="hash")
    endpoints: list[EndpointSpec] = []
    models: dict[str, ModelSpec] = {}

    for m in _PY_HTTP_RE.finditer(cleaned):
        method = m.group(1).upper()
        raw_url = m.group(3)
        norm_path, path_params, query_params = normalize_url_to_path(raw_url)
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
                ecosystem="python",
            )
        )

    for m in _PY_MODEL_RE.finditer(cleaned):
        name = m.group(1) or m.group(2)
        body = m.group(3)
        fields: dict[str, FieldSpec] = {}
        for line in body.splitlines():
            s = line.strip()
            if not s or s.startswith(("#", "def ", "async def ", "class ", "\"\"\"", "'''", "@")):
                continue
            fm = re.match(r"^([a-z_][a-zA-Z0-9_]*)\s*:\s*([^=#\n]+)", s)
            if not fm:
                continue
            fname, raw_t = fm.group(1), fm.group(2).strip()
            if fname.startswith("_") and fname != "_id":
                continue
            ir_t, items_t, ref = normalize_type_name(raw_t)
            fields[fname] = FieldSpec(
                name=fname,
                field_type=ir_t,
                optional="=" in s,
                nullable=("None" in raw_t or "Optional" in raw_t),
                items_type=items_t,
                ref_model=ref,
            )
        if fields:
            models[name] = ModelSpec(name=name, fields=fields, source_file=source_file, language="python")

    return endpoints, models


def extract_go(text: str, source_file: str) -> tuple[list[EndpointSpec], dict[str, ModelSpec]]:
    cleaned = strip_comments(text, style="c")
    endpoints: list[EndpointSpec] = []
    models: dict[str, ModelSpec] = {}

    for m in _GO_HTTP_RE.finditer(cleaned):
        if m.group(1):
            method = m.group(1).upper()
            raw_url = m.group(2)
        else:
            method = m.group(3).upper()
            raw_url = m.group(4)
        norm_path, path_params, query_params = normalize_url_to_path(raw_url)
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
                ecosystem="go",
            )
        )

    for m in _GO_STRUCT_START_RE.finditer(cleaned):
        name = m.group(1)
        body, _ = extract_balanced(cleaned, m.end() - 1, "{", "}", max_len=12000)
        if not body:
            continue
        fields: dict[str, FieldSpec] = {}
        for line in body.splitlines():
            s = line.strip()
            fm = re.match(r"^([A-Z][A-Za-z0-9_]*)\s+([^\s`]+)(?:\s+`([^`]+)`)?", s)
            if not fm:
                continue
            go_name, raw_t, tag = fm.group(1), fm.group(2), fm.group(3) or ""
            is_ptr = raw_t.startswith("*")
            jm = re.search(r'json:"([^"]*)"', tag)
            optional = False
            if jm:
                tag_parts = jm.group(1).split(",")
                tag_name = tag_parts[0]
                if tag_name == "-":
                    # json:"-" explicitly omits this field from JSON serialization
                    continue
                optional = "omitempty" in tag_parts[1:]
                fname = tag_name if tag_name else (go_name[0].lower() + go_name[1:])
            else:
                fname = go_name[0].lower() + go_name[1:]
            ir_t, items_t, ref = normalize_type_name(raw_t.lstrip("*"))
            fields[fname] = FieldSpec(
                name=fname,
                field_type=ir_t,
                optional=optional,
                nullable=is_ptr,
                items_type=items_t,
                ref_model=ref,
            )
        if fields:
            models[name] = ModelSpec(name=name, fields=fields, source_file=source_file, language="go")

    return endpoints, models


def extract_rust(text: str, source_file: str) -> tuple[list[EndpointSpec], dict[str, ModelSpec]]:
    cleaned = strip_comments(text, style="c")
    endpoints: list[EndpointSpec] = []
    models: dict[str, ModelSpec] = {}

    for m in _RUST_REQWEST_RE.finditer(cleaned):
        method = m.group(1).upper()
        raw_url = m.group(2)
        norm_path, path_params, query_params = normalize_url_to_path(raw_url)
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
                ecosystem="rust",
            )
        )

    for m in _RUST_STRUCT_START_RE.finditer(cleaned):
        name = m.group(1)
        body, _ = extract_balanced(cleaned, m.end() - 1, "{", "}", max_len=12000)
        if not body:
            continue
        fields: dict[str, FieldSpec] = {}
        pending_rename: str | None = None
        for line in body.splitlines():
            s = line.strip()
            if not s:
                continue
            rm = re.search(r'#\[serde\([^\]]*rename\s*=\s*"([^"]+)"', s)
            if rm:
                pending_rename = rm.group(1)
                continue
            if s.startswith("#["):
                continue
            fm = re.match(r"^(?:pub(?:\([^)]*\))?\s+)?([a-z_][a-zA-Z0-9_]*)\s*:\s*([^,\n]+)", s)
            if not fm:
                pending_rename = None
                continue
            fname = pending_rename or fm.group(1)
            pending_rename = None
            raw_t = fm.group(2).strip().rstrip(",")
            ir_t, items_t, ref = normalize_type_name(raw_t)
            fields[fname] = FieldSpec(
                name=fname,
                field_type=ir_t,
                nullable=raw_t.startswith("Option<"),
                items_type=items_t,
                ref_model=ref,
            )
        if fields:
            models[name] = ModelSpec(name=name, fields=fields, source_file=source_file, language="rust")

    return endpoints, models
