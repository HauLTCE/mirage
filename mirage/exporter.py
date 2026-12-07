"""OpenAPI 3.1, Markdown, and seed snapshot exporters for Mirage."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .models import FieldSpec, MirageConfig, ModelSpec, ScanResult
from .store import StateStore


def _field_to_openapi_schema(field: FieldSpec, known_models: set[str]) -> dict[str, Any]:
    if field.field_type == "array":
        items: dict[str, Any]
        if field.ref_model and field.ref_model in known_models:
            items = {"$ref": f"#/components/schemas/{field.ref_model}"}
        else:
            items = {"type": field.items_type or "string"}
        schema: dict[str, Any] = {"type": ["array", "null"] if field.nullable else "array", "items": items}
        return schema

    if field.ref_model and field.ref_model in known_models:
        ref_obj: dict[str, Any] = {"$ref": f"#/components/schemas/{field.ref_model}"}
        if field.nullable:
            return {"anyOf": [ref_obj, {"type": "null"}]}
        return ref_obj

    base_type = field.field_type if field.field_type != "any" else "object"
    schema = {"type": [base_type, "null"] if (field.nullable and base_type != "null") else base_type}
    if field.enum_values:
        schema["enum"] = list(field.enum_values)
    if field.example is not None:
        schema["example"] = field.example
    return schema


def _model_to_openapi_schema(model: ModelSpec, known_models: set[str]) -> dict[str, Any]:
    props: dict[str, Any] = {}
    required: list[str] = []
    for fname, fspec in model.fields.items():
        props[fname] = _field_to_openapi_schema(fspec, known_models)
        if not fspec.optional:
            required.append(fname)
    schema: dict[str, Any] = {"type": "object", "properties": props}
    if required:
        schema["required"] = required
    return schema


def _mirage_path_to_openapi(path: str) -> str:
    return re.sub(r":([A-Za-z_][A-Za-z0-9_]*)", r"{\1}", path)


def build_openapi_spec(
    scan_result: ScanResult,
    title: str | None = None,
    version: str = "1.0.0",
    config: MirageConfig | None = None,
) -> dict[str, Any]:
    """Generate a valid OpenAPI 3.1.0 dictionary from a ScanResult."""
    proj_name = title or f"{Path(scan_result.root_dir).name} API (inferred by mirage)"
    known_models = set(scan_result.models.keys())
    paths: dict[str, dict[str, Any]] = {}
    uses_auth = bool(config and config.require_auth)

    for ep in scan_result.endpoints:
        oa_path = _mirage_path_to_openapi(ep.path)
        paths.setdefault(oa_path, {})

        params: list[dict[str, Any]] = []
        seen_params: set[tuple[str, str]] = set()
        for pp in ep.path_params:
            if (pp, "path") not in seen_params:
                seen_params.add((pp, "path"))
                params.append({"name": pp, "in": "path", "required": True, "schema": {"type": "string"}})
        for qp in ep.query_params:
            if (qp, "query") not in seen_params:
                seen_params.add((qp, "query"))
                params.append({"name": qp, "in": "query", "required": False, "schema": {"type": "string"}})

        if ep.response_model and ep.response_model in known_models:
            item_schema: dict[str, Any] = {"$ref": f"#/components/schemas/{ep.response_model}"}
        else:
            item_schema = {"type": "object"}

        if ep.request_model and ep.request_model in known_models:
            req_schema: dict[str, Any] = {"$ref": f"#/components/schemas/{ep.request_model}"}
        else:
            req_schema = item_schema

        resp_schema = {"type": "array", "items": item_schema} if ep.is_collection else item_schema

        responses: dict[str, Any] = {}
        if ep.method == "DELETE" and ep.status_code == 204:
            responses["204"] = {"description": "Deleted"}
        else:
            code = str(ep.status_code or 200)
            responses[code] = {
                "description": "Success",
                "content": {"application/json": {"schema": resp_schema}},
            }

        if ep.method in {"POST", "PUT", "PATCH"}:
            responses.setdefault("400", {"description": "Bad Request"})
        if ep.requires_auth or (config and config.require_auth):
            uses_auth = True
            responses.setdefault("401", {"description": "Unauthorized"})
        if ep.is_item:
            responses.setdefault("404", {"description": "Not Found"})

        operation: dict[str, Any] = {
            "summary": f"{ep.method} {oa_path}",
            "tags": [ep.collection or "default"],
            "responses": responses,
        }
        if params:
            operation["parameters"] = params
        if ep.method in {"POST", "PUT", "PATCH"}:
            operation["requestBody"] = {
                "required": ep.method != "PATCH",
                "content": {"application/json": {"schema": req_schema}},
            }
        if ep.requires_auth or (config and config.require_auth):
            operation["security"] = [{"bearerAuth": []}]

        paths[oa_path][ep.method.lower()] = operation

    # Include custom mirage.json route overrides
    if config:
        for ov in config.routes:
            oa_path = _mirage_path_to_openapi(ov.path)
            paths.setdefault(oa_path, {})
            methods = ["get"] if ov.method == "*" else [ov.method.lower()]
            for m in methods:
                paths[oa_path][m] = {
                    "summary": f"{m.upper()} {oa_path} (override)",
                    "tags": ["overrides"],
                    "responses": {
                        str(ov.status): {
                            "description": "Custom override response",
                            "content": {"application/json": {"schema": {"type": "object"}}},
                        }
                    },
                }

    # Include GraphQL endpoint if operations were discovered
    if scan_result.graphql_ops:
        gql_path = (config.graphql_endpoint if config else scan_result.graphql_endpoint) or "/graphql"
        paths.setdefault(gql_path, {})
        paths[gql_path]["post"] = {
            "summary": f"GraphQL ({len(scan_result.graphql_ops)} operations)",
            "tags": ["graphql"],
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "query": {"type": "string"},
                                "operationName": {"type": ["string", "null"]},
                                "variables": {"type": "object"},
                            },
                            "required": ["query"],
                        }
                    }
                },
            },
            "responses": {"200": {"description": "GraphQL response"}},
        }

    schemas = {
        name: _model_to_openapi_schema(mspec, known_models)
        for name, mspec in scan_result.models.items()
    }

    components: dict[str, Any] = {"schemas": schemas}
    if uses_auth:
        components["securitySchemes"] = {
            "bearerAuth": {
                "type": "http",
                "scheme": "bearer",
            }
        }

    return {
        "openapi": "3.1.0",
        "info": {
            "title": proj_name,
            "version": version,
            "description": f"Automatically inferred from {scan_result.files_scanned} source files by mirage.",
        },
        "paths": paths,
        "components": components,
    }


def export_openapi(
    scan_result: ScanResult,
    out_path: str | Path | None = None,
    config: MirageConfig | None = None,
) -> str:
    """Serialize OpenAPI 3.1.0 JSON and optionally write it to disk."""
    spec = build_openapi_spec(scan_result, config=config)
    text = json.dumps(spec, indent=2) + "\n"
    if out_path is not None:
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    return text


def export_seed(
    scan_result: ScanResult,
    seed: int = 42,
    initial_count: int = 5,
    out_path: str | Path | None = None,
    seed_data: dict[str, list[dict[str, Any]]] | None = None,
) -> str:
    """Export deterministic initial seed data as JSON."""
    store = StateStore(scan_result, seed=seed, initial_count=initial_count, seed_data=seed_data)
    text = json.dumps(store.snapshot(), indent=2) + "\n"
    if out_path is not None:
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    return text


def _md_escape(val: str) -> str:
    return val.replace("|", "\\|").replace("\n", " ")


def export_markdown(scan_result: ScanResult, out_path: str | Path | None = None) -> str:
    """Export a complete Markdown API summary including endpoints, models, and GraphQL ops."""
    lines = [
        f"# API Summary ({Path(scan_result.root_dir).name})",
        "",
        f"- Files scanned: {scan_result.files_scanned}",
        f"- Ecosystems: {', '.join(scan_result.ecosystems_detected) or 'none'}",
        f"- REST endpoints: {len(scan_result.endpoints)}",
        f"- Models: {len(scan_result.models)}",
        f"- GraphQL operations: {len(scan_result.graphql_ops)}",
        "",
        "## Endpoints",
        "",
        "| Method | Path | Collection | Model | Auth | Query Params | Source |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for ep in scan_result.endpoints:
        qps = ", ".join(ep.query_params) if ep.query_params else "-"
        auth = "yes" if ep.requires_auth else "-"
        src = f"{ep.source_file}:{ep.line_number}" if ep.source_file else "-"
        lines.append(
            f"| `{_md_escape(ep.method)}` | `{_md_escape(ep.path)}` | `{_md_escape(ep.collection)}` "
            f"| `{_md_escape(ep.response_model or '-')}` | {auth} | `{_md_escape(qps)}` | `{_md_escape(src)}` |"
        )

    if scan_result.models:
        lines.extend(["", "## Models", ""])
        for name, mspec in scan_result.models.items():
            lines.append(f"### `{_md_escape(name)}` ({_md_escape(mspec.language)})")
            lines.append("")
            lines.append("| Field | Type | Optional | Nullable |")
            lines.append("| --- | --- | --- | --- |")
            for fname, fspec in mspec.fields.items():
                tlabel = fspec.ref_model or fspec.field_type
                if fspec.field_type == "array":
                    tlabel = f"{fspec.ref_model or fspec.items_type or 'string'}[]"
                lines.append(
                    f"| `{_md_escape(fname)}` | `{_md_escape(tlabel)}` | "
                    f"{'yes' if fspec.optional else 'no'} | {'yes' if fspec.nullable else 'no'} |"
                )
            lines.append("")

    if scan_result.graphql_ops:
        lines.extend(
            [
                "## GraphQL Operations",
                "",
                "| Type | Name | Root Field | Selection Fields | Source |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for op in scan_result.graphql_ops:
            fields = ", ".join(op.selection_fields) if op.selection_fields else "-"
            src = f"{op.source_file}:{op.line_number}" if op.source_file else "-"
            lines.append(
                f"| `{_md_escape(op.op_type)}` | `{_md_escape(op.name)}` | `{_md_escape(op.root_field)}` "
                f"| `{_md_escape(fields)}` | `{_md_escape(src)}` |"
            )

    text = "\n".join(lines) + "\n"
    if out_path is not None:
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    return text
