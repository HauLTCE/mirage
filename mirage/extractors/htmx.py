"""HTML / HTMX / template endpoint extractor."""

from __future__ import annotations

import re

from ..models import EndpointSpec, ModelSpec
from .common import (
    VALID_HTTP_METHODS,
    infer_collection_name,
    line_number_at,
    normalize_url_to_path,
    strip_comments,
)

# HTMX attributes: hx-get="/api/items", data-hx-post='/api/items', hx-delete=/api/items/1
_HTMX_ATTR_RE = re.compile(
    r"\b(?:data-)?hx-(get|post|put|patch|delete)\s*=\s*(?:([\"'])([^\"'\n]+)\2|([^\s\"'=<>`]+))",
    re.IGNORECASE,
)

# Standard HTML forms targeting API paths: <form action="/api/contact" method="POST">
_FORM_TAG_RE = re.compile(r"<form\b((?:[^\"'>]|\"[^\"]*\"|'[^']*')*)>", re.IGNORECASE)
_ACTION_RE = re.compile(r"\baction\s*=\s*(?:([\"'])([^\"'\n]+)\1|([^\s\"'=<>`]+))", re.IGNORECASE)
_METHOD_RE = re.compile(r"\bmethod\s*=\s*(?:([\"'])([A-Za-z]+)\1|([A-Za-z]+))", re.IGNORECASE)
_AUTH_HINT_RE = re.compile(r"\b(?:Authorization|Bearer|x-api-key|api-key)\b", re.IGNORECASE)


def extract_htmx(text: str, source_file: str) -> tuple[list[EndpointSpec], dict[str, ModelSpec]]:
    """Extract HTMX and HTML form endpoints."""
    cleaned = strip_comments(text, style="html")
    endpoints: list[EndpointSpec] = []

    for m in _HTMX_ATTR_RE.finditer(cleaned):
        method = m.group(1).upper()
        raw_url = m.group(3) or m.group(4) or ""
        norm_path, path_params, query_params = normalize_url_to_path(raw_url)
        if not norm_path:
            continue
        # Check surrounding tag attributes for hx-headers auth hints
        tag_end = cleaned.find(">", m.end())
        tag_slice = cleaned[max(0, m.start() - 120) : (tag_end if tag_end != -1 else m.end() + 120)]
        requires_auth = bool(_AUTH_HINT_RE.search(tag_slice))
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
                requires_auth=requires_auth,
                status_code=201 if method == "POST" else (204 if method == "DELETE" else 200),
                source_file=source_file,
                line_number=line_number_at(cleaned, m.start()),
                ecosystem="htmx",
            )
        )

    for m in _FORM_TAG_RE.finditer(cleaned):
        attrs = m.group(1)
        am = _ACTION_RE.search(attrs)
        if not am:
            continue
        raw_url = am.group(2) or am.group(3) or ""
        mm = _METHOD_RE.search(attrs)
        method = (mm.group(2) or mm.group(3)).upper() if mm else "GET"
        if method not in VALID_HTTP_METHODS:
            continue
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
                ecosystem="html-form",
            )
        )

    return endpoints, {}
