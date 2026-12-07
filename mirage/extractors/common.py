"""Shared URL normalization, type mapping, comment stripping, and balanced-block utilities."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

VALID_HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}

# Assets / non-API paths we should skip when scanning URLs
STATIC_ASSET_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".avif",
    ".css", ".scss", ".less", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".mp3", ".mp4", ".webm", ".wav", ".ogg",
    ".pdf", ".zip", ".tar", ".gz", ".map", ".wasm",
}

# Known non-API third-party hosts (CDNs, fonts, docs, schemas, stores)
_NON_API_HOSTS = {
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "cdn.jsdelivr.net",
    "unpkg.com",
    "cdnjs.cloudflare.com",
    "www.w3.org",
    "w3.org",
    "schema.org",
    "json-schema.org",
    "developer.mozilla.org",
    "apps.apple.com",
    "play.google.com",
}

# Dynamic interpolation patterns across JS/TS, Dart, Swift, Kotlin, C#, Python, Go, Rust
_DYNAMIC_SEG_PATTERNS = [
    re.compile(r"\$\{[^}]+\}"),            # JS/TS/Kotlin/Dart: ${id}, ${user.id}
    re.compile(r"\\\([^)]+\)"),            # Swift: \(id)
    re.compile(r"\{([a-zA-Z_][\w.]*)\}"),  # Python/C#/Retrofit/OpenAPI: {id}, {userId}
    re.compile(r"\$([a-zA-Z_]\w*)"),       # Dart/Kotlin: $id
    re.compile(r"%[sdvf]"),                # Go/C/Python printf: %s, %d
]

# Leading base URL variable patterns like ${API_URL}/users, ${SERVER}/users, $baseUrl/users
_BASE_URL_PREFIX_RE = re.compile(
    r"^(?:"
    r"\$\{[^}]*(?:url|base|api|host|origin|endpoint|server|backend|service|domain|prefix|env)[^}]*\}"
    r"|\$\{[A-Z][A-Z0-9_]*\}"
    r"|\$[a-zA-Z_]*(?:url|base|api|host|origin|server|backend)[a-zA-Z_]*"
    r"|\{[^}]*(?:url|base|api|host|server|backend)[^}]*\}"
    r")",
    re.IGNORECASE,
)

# Common singular/plural helpers and invariant nouns
_IRREGULAR_SINGULARS = {
    "people": "person",
    "children": "child",
    "men": "man",
    "women": "woman",
    "categories": "category",
    "companies": "company",
    "entries": "entry",
    "queries": "query",
    "stories": "story",
    "addresses": "address",
    "statuses": "status",
    "status": "status",
    "news": "news",
    "data": "data",
    "series": "series",
    "species": "species",
    "bus": "bus",
    "buses": "bus",
    "campus": "campus",
    "campuses": "campus",
    "analysis": "analysis",
    "analyses": "analysis",
    "basis": "basis",
    "crisis": "crisis",
    "alias": "alias",
    "aliases": "alias",
}


def line_number_at(text: str, pos: int) -> int:
    """Return 1-based line number for character offset pos."""
    return text.count("\n", 0, max(0, pos)) + 1


def strip_comments(text: str, style: str = "c") -> str:
    """
    Strip comments while preserving string literals and exact line/column offsets.
    style:
      - 'c': // line comments and /* ... */ block comments (JS/TS/Dart/Swift/Kotlin/Java/C#/Go/Rust)
      - 'hash': # line comments (Python, GraphQL, YAML)
      - 'html': <!-- ... --> comments
    """
    if style == "html":
        return re.sub(
            r"<!--[\s\S]*?-->",
            lambda m: "".join("\n" if c == "\n" else " " for c in m.group(0)),
            text,
        )

    out: list[str] = []
    i = 0
    n = len(text)
    in_str: str | None = None
    triple = False

    while i < n:
        ch = text[i]

        if in_str is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if triple:
                if text[i : i + 3] == in_str * 3:
                    out.append(text[i + 1])
                    out.append(text[i + 2])
                    in_str = None
                    triple = False
                    i += 3
                    continue
            elif ch == in_str:
                in_str = None
            i += 1
            continue

        # Detect string start
        if style == "hash" and ch in ("'", '"') and text[i : i + 3] == ch * 3:
            in_str = ch
            triple = True
            out.append(text[i : i + 3])
            i += 3
            continue
        if ch in ("'", '"') or (style == "c" and ch == "`"):
            in_str = ch
            triple = False
            out.append(ch)
            i += 1
            continue

        # Detect comments
        if style == "c":
            if ch == "/" and i + 1 < n and text[i + 1] == "/":
                out.append("  ")
                i += 2
                while i < n and text[i] != "\n":
                    out.append(" ")
                    i += 1
                continue
            if ch == "/" and i + 1 < n and text[i + 1] == "*":
                out.append("  ")
                i += 2
                while i < n:
                    if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                        out.append("  ")
                        i += 2
                        break
                    out.append("\n" if text[i] == "\n" else " ")
                    i += 1
                continue
        elif style == "hash":
            if ch == "#":
                while i < n and text[i] != "\n":
                    out.append(" ")
                    i += 1
                continue

        out.append(ch)
        i += 1

    return "".join(out)


def extract_balanced(
    text: str,
    open_pos: int,
    open_ch: str = "{",
    close_ch: str = "}",
    max_len: int = 16000,
) -> tuple[str, int]:
    """
    Extract substring strictly inside balanced delimiters starting at open_pos.
    Ignores delimiters inside single, double, or backtick strings.
    Returns (inner_content, close_pos) or ('', -1) if unbalanced.
    """
    if open_pos < 0 or open_pos >= len(text) or text[open_pos] != open_ch:
        return "", -1

    depth = 0
    end = min(len(text), open_pos + max_len)
    in_str: str | None = None
    i = open_pos

    while i < end:
        ch = text[i]
        if in_str is not None:
            if ch == "\\" and i + 1 < end:
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue

        if ch in ("'", '"', "`"):
            in_str = ch
            i += 1
            continue

        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[open_pos + 1 : i], i
        i += 1

    return "", -1


def _split_top_level(text: str, sep: str = ",") -> list[str]:
    """Split text on sep only at nesting depth 0 (outside <>, [], (), {})."""
    parts: list[str] = []
    depth = 0
    start = 0
    for idx, ch in enumerate(text):
        if ch in "<[({":
            depth += 1
        elif ch in ">])}":
            depth = max(0, depth - 1)
        elif ch == sep and depth == 0:
            parts.append(text[start:idx].strip())
            start = idx + 1
    parts.append(text[start:].strip())
    return [p for p in parts if p]


def normalize_type_name(raw_type: str) -> tuple[str, str | None, str | None]:
    """
    Normalize a language-specific type string to (ir_type, items_type, ref_model).
    Examples:
        'string' -> ('string', None, None)
        'User[]' -> ('array', 'object', 'User')
        'list[User]' -> ('array', 'object', 'User')
        'Option<i64>' -> ('integer', None, None)
        '[]*User' -> ('array', 'object', 'User')
    """
    cleaned = raw_type.strip()
    if not cleaned:
        return ("string", None, None)

    # Strip leading readonly / pointer / ref qualifiers
    cleaned = re.sub(r"^(?:readonly\s+|mut\s+|&mut\s+|&|\*+)", "", cleaned).strip()

    # Handle union with null / undefined / None on EITHER side: 'null | User', 'str | None', 'User | undefined'
    if "|" in cleaned:
        union_parts = _split_top_level(cleaned, "|")
        non_null = [p for p in union_parts if p.lower() not in {"null", "undefined", "none", "nil"}]
        if non_null:
            cleaned = non_null[0]

    cleaned = cleaned.rstrip("?").strip()
    cleaned = re.sub(r"^(?:readonly\s+|&mut\s+|&|\*+)", "", cleaned).strip()

    # Unwrap angle-bracket wrappers: Promise<T>, Option<T>, Result<T, E>, Vec<T>, etc.
    angle_wrapper_re = re.compile(
        r"^(Promise|Observable|AxiosResponse|HttpResponse|Response|ApiResponse|Result|Option|Optional|Task|ActionResult|Call|Future|Single|Flowable|Maybe|Box|Arc|Rc|Vec)\s*<(.+)>$"
    )
    # Unwrap square-bracket wrappers (Python): Optional[T], Annotated[T, ...]
    bracket_wrapper_re = re.compile(r"^(Optional|Annotated|Final|ClassVar)\s*\[(.+)\]$")

    for _ in range(8):
        am = angle_wrapper_re.match(cleaned)
        if am:
            wrapper_name, inner = am.group(1), am.group(2).strip()
            if wrapper_name == "Vec":
                cleaned = f"{inner}[]"
                break
            # For multi-arg wrappers like Result<User, Error>, keep first type argument
            first_arg = _split_top_level(inner, ",")[0]
            cleaned = first_arg
            continue
        bm = bracket_wrapper_re.match(cleaned)
        if bm:
            inner = bm.group(2).strip()
            cleaned = _split_top_level(inner, ",")[0]
            continue
        break

    # Array patterns: T[], Array<T>, List<T>, list[T], Sequence[T], [T], []T, []*T
    if cleaned.endswith("[]"):
        inner = cleaned[:-2].strip()
        item_t, _, ref = normalize_type_name(inner)
        return ("array", item_t, ref)

    arr_angle_m = re.match(
        r"^(?:Array|ReadonlyArray|List|IList|IEnumerable|ICollection|IReadOnlyList|IReadOnlyCollection|Set|Sequence|MutableList|ArrayList)\s*<(.+)>$",
        cleaned,
    )
    if arr_angle_m:
        item_t, _, ref = normalize_type_name(arr_angle_m.group(1).strip())
        return ("array", item_t, ref)

    arr_bracket_m = re.match(
        r"^(?:list|List|set|Set|frozenset|Sequence|MutableSequence|Iterable|Collection|tuple|Tuple)\s*\[(.+)\]$",
        cleaned,
    )
    if arr_bracket_m:
        first_arg = _split_top_level(arr_bracket_m.group(1).strip(), ",")[0]
        item_t, _, ref = normalize_type_name(first_arg)
        return ("array", item_t, ref)

    if cleaned.startswith("[]"):
        item_t, _, ref = normalize_type_name(cleaned[2:].strip())
        return ("array", item_t, ref)

    if cleaned.startswith("[") and cleaned.endswith("]") and ":" not in cleaned:
        item_t, _, ref = normalize_type_name(cleaned[1:-1].strip())
        return ("array", item_t, ref)

    # Map/Record/Dict generics (both <K, V> and [K, V] and Go map[K]V)
    if re.match(r"^(?:Record|Map|Dict|dict|Dictionary|HashMap|BTreeMap|Mapping|MutableMapping)\s*[<\[]", cleaned):
        return ("object", None, None)
    if re.match(r"^map\[[^\]]+\]", cleaned):
        return ("object", None, None)

    low = cleaned.lower()
    if low in {"str", "string", "char", "uuid", "guid", "date", "datetime", "localdatetime", "instant", "url", "uri", "text", "time.time"}:
        return ("string", None, None)
    if low in {
        "int", "int8", "int16", "int32", "int64", "integer", "long", "short", "byte",
        "uint", "uint8", "uint16", "uint32", "uint64", "usize", "isize",
        "i8", "i16", "i32", "i64", "i128", "u8", "u16", "u32", "u64", "u128", "bigint",
    }:
        return ("integer", None, None)
    if low in {"float", "float32", "float64", "double", "decimal", "number", "f32", "f64"}:
        return ("number", None, None)
    if low in {"bool", "boolean"}:
        return ("boolean", None, None)
    if low in {"any", "unknown", "dynamic", "object", "dict", "map", "record", "json", "value", "interface{}"}:
        return ("object", None, None)
    if low in {"null", "none", "nil", "void", "unit", "never"}:
        return ("null", None, None)

    # Named model reference (PascalCase or identifier)
    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", cleaned):
        return ("object", None, cleaned)

    return ("string", None, None)


def extract_param_name(expr: str) -> str:
    """Turn a template expression like '${user.userId}' or '{order_id}' into a clean param name."""
    inner = expr.strip()
    for prefix, suffix in (("${", "}"), ("\\(", ")"), ("{", "}"), ("$", "")):
        if inner.startswith(prefix) and (not suffix or inner.endswith(suffix)):
            inner = inner[len(prefix) : len(inner) - len(suffix) if suffix else len(inner)]
            break
    parts = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", inner)
    if not parts:
        return "id"
    candidate = parts[-1]
    if candidate.lower() in {"tostring", "value", "current", "trim", "encodeuricomponent"} and len(parts) >= 2:
        candidate = parts[-2]
    return candidate


def _unique_param(base: str, used: list[str], prev_seg: str | None = None) -> str:
    """Ensure every path parameter name in a route is unique."""
    candidate = re.sub(r"[^A-Za-z0-9_]", "", base) or "id"
    if candidate[0].isdigit():
        candidate = f"p_{candidate}"
    if candidate not in used:
        return candidate
    if prev_seg and not prev_seg.startswith(":"):
        sing = re.sub(r"[^A-Za-z0-9_]", "", singularize(prev_seg))
        if sing:
            alt = f"{sing}Id" if candidate == "id" else f"{sing}_{candidate}"
            if alt not in used:
                return alt
    idx = 2
    while f"{candidate}_{idx}" in used:
        idx += 1
    return f"{candidate}_{idx}"


def normalize_url_to_path(
    raw_url: str,
    *,
    allow_bare_segment: bool = False,
) -> tuple[str | None, list[str], list[str]]:
    """
    Normalize a raw URL or path template into (normalized_path, path_params, query_params).
    Returns (None, [], []) if the URL is not a valid API path (e.g., static asset, mailto, hash).
    """
    if not raw_url:
        return (None, [], [])

    url = raw_url.strip().strip("\"'`")
    if not url:
        return (None, [], [])

    # Reject non-HTTP schemes and fragment-only links
    if url.startswith(("#", "mailto:", "tel:", "javascript:", "data:", "ws:", "wss:", "blob:", "about:")):
        return (None, [], [])

    # Strip leading base URL interpolation: ${API_BASE}/users -> /users
    url = _BASE_URL_PREFIX_RE.sub("", url).strip()

    # If full http(s) URL, validate host and extract path + query
    if re.match(r"^https?://", url, re.IGNORECASE):
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if host in _NON_API_HOSTS:
            return (None, [], [])
        path_part = parsed.path or ""
        if not path_part or path_part == "/":
            return (None, [], [])
        query_part = parsed.query
    else:
        if "?" in url:
            path_part, query_part = url.split("?", 1)
        else:
            path_part, query_part = url, ""

    # Strip fragment
    if "#" in path_part:
        path_part = path_part.split("#", 1)[0]
    if "#" in query_part:
        query_part = query_part.split("#", 1)[0]

    path_part = path_part.strip()
    if not path_part:
        return (None, [], [])

    # Check static assets
    low_path = path_part.lower()
    for ext in STATIC_ASSET_EXTS:
        if low_path.endswith(ext):
            return (None, [], [])

    # Ensure leading slash
    if not path_part.startswith("/"):
        if (
            "/" in path_part
            or path_part in {"graphql", "health", "login", "logout", "register", "me", "auth"}
            or (allow_bare_segment and re.match(r"^[A-Za-z][A-Za-z0-9_-]{1,40}$", path_part))
        ):
            path_part = "/" + path_part
        else:
            return (None, [], [])

    # Collapse duplicate slashes
    path_part = re.sub(r"/{2,}", "/", path_part)

    # Normalize dynamic path segments into unique :paramName tokens
    path_params: list[str] = []
    raw_segments = [s for s in path_part.split("/") if s]
    norm_segments: list[str] = []

    for idx, seg in enumerate(raw_segments):
        prev_seg = norm_segments[-1] if norm_segments else None

        if seg.startswith(":") and len(seg) > 1:
            param = _unique_param(seg[1:], path_params, prev_seg)
            path_params.append(param)
            norm_segments.append(f":{param}")
            continue

        matched_dyn = False
        for pat in _DYNAMIC_SEG_PATTERNS:
            m = pat.search(seg)
            if m:
                param = _unique_param(extract_param_name(m.group(0)), path_params, prev_seg)
                path_params.append(param)
                # Preserve static prefix/suffix if only part of the segment is dynamic (e.g. user-${id})
                if m.start() > 0 or m.end() < len(seg):
                    replaced = seg[: m.start()] + f":{param}" + seg[m.end() :]
                    norm_segments.append(replaced)
                else:
                    norm_segments.append(f":{param}")
                matched_dyn = True
                break
        if matched_dyn:
            continue

        # Numeric literal segment like /users/42 -> /users/:id (skip 4-digit years before another static segment)
        if seg.isdigit() and norm_segments and not norm_segments[-1].startswith(":"):
            num_val = int(seg)
            has_next_static = idx + 1 < len(raw_segments) and not raw_segments[idx + 1].isdigit()
            if 1900 <= num_val <= 2100 and has_next_static:
                norm_segments.append(seg)
                continue
            param = _unique_param("id", path_params, prev_seg)
            path_params.append(param)
            norm_segments.append(f":{param}")
            continue

        norm_segments.append(seg)

    if not norm_segments:
        return (None, [], [])

    normalized_path = "/" + "/".join(norm_segments)

    # Extract query param names
    query_params: list[str] = []
    if query_part:
        for k in parse_qs(query_part, keep_blank_values=True).keys():
            clean_k = re.sub(r"[^A-Za-z0-9_.-]", "", k)
            if clean_k and clean_k not in query_params:
                query_params.append(clean_k)
        for qm in re.finditer(r"(?:^|&)([A-Za-z_][A-Za-z0-9_.-]*)=", query_part):
            k = qm.group(1)
            if k not in query_params:
                query_params.append(k)

    return (normalized_path, path_params, query_params)


def infer_collection_name(path: str) -> tuple[str, bool]:
    """
    Infer the logical resource collection name and whether the path targets a single item.
    Examples:
        /api/v1/users -> ('users', False)
        /api/v1/users/:id -> ('users', True)
        /api/users/:userId/orders -> ('orders', False)
        /api/users/:userId/orders/:orderId -> ('orders', True)
    """
    raw_segs = [s for s in path.strip("/").split("/") if s]
    non_prefix = [
        s for s in raw_segs
        if not re.match(r"^(?:api|rest|v\d+|public|private|internal)$", s, re.IGNORECASE)
    ]
    if not non_prefix:
        non_prefix = raw_segs

    is_item = bool(non_prefix and ":" in non_prefix[-1])
    collection = "items"
    for seg in reversed(non_prefix):
        if ":" not in seg:
            collection = re.sub(r"[^A-Za-z0-9_-]", "", seg).lower() or "items"
            break
    return (collection, is_item)


def singularize(name: str) -> str:
    """Best-effort singular form for matching collection names to model names."""
    low = name.lower().strip()
    if low in _IRREGULAR_SINGULARS:
        return _IRREGULAR_SINGULARS[low]
    if low.endswith("ies") and len(low) > 3:
        return low[:-3] + "y"
    if low.endswith(("ses", "xes", "zes", "ches", "shes")) and len(low) > 3:
        return low[:-2]
    if low.endswith("s") and not low.endswith(("ss", "us", "is")) and len(low) > 1:
        return low[:-1]
    return low
