"""OpenAPI 3.x / Swagger 2.0 JSON and YAML specification extractor."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

from ..models import EndpointSpec, FieldSpec, ModelSpec
from .common import VALID_HTTP_METHODS, infer_collection_name, line_number_at, normalize_url_to_path


def _parse_yaml_scalar(val: str) -> Any:
    s = val.strip()
    if not s or s in {"null", "~", "Null", "NULL"}:
        return None
    if s in {"true", "True", "TRUE"}:
        return True
    if s in {"false", "False", "FALSE"}:
        return False
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        return s[1:-1]
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_yaml_scalar(p) for p in inner.split(",")]
    if s.startswith("{") and s.endswith("}"):
        try:
            return json.loads(s)
        except ValueError:
            return {}
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return s


def _load_minimal_yaml(text: str) -> Any:
    """
    Zero-dependency minimal YAML loader supporting the indentation-based mappings,
    sequences, and inline scalars used in OpenAPI 3.x / Swagger 2.0 YAML files.
    """
    raw_lines: list[tuple[int, str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped in {"---", "..."}:
            continue
        # Strip trailing unquoted comments
        in_q: str | None = None
        clean_chars: list[str] = []
        for idx, ch in enumerate(line):
            if in_q:
                clean_chars.append(ch)
                if ch == in_q:
                    in_q = None
            elif ch in ("'", '"'):
                in_q = ch
                clean_chars.append(ch)
            elif ch == "#" and (idx == 0 or line[idx - 1].isspace()):
                break
            else:
                clean_chars.append(ch)
        cleaned = "".join(clean_chars).rstrip()
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        raw_lines.append((indent, cleaned.strip()))

    if not raw_lines:
        return None

    def parse_block(start: int, min_indent: int) -> tuple[Any, int]:
        if start >= len(raw_lines):
            return None, start
        first_indent, first_content = raw_lines[start]
        if first_content.startswith("- ") or first_content == "-":
            arr: list[Any] = []
            idx = start
            while idx < len(raw_lines):
                ind, content = raw_lines[idx]
                if ind < min_indent or ind != first_indent or not (content.startswith("- ") or content == "-"):
                    break
                rest = content[2:].strip() if content.startswith("- ") else ""
                if not rest:
                    child, idx = parse_block(idx + 1, ind + 1)
                    arr.append(child)
                elif ":" in rest and not rest.startswith(("'", '"', "{", "[")):
                    # Inline mapping inside list item (`- name: id`)
                    k, _, v = rest.partition(":")
                    item_dict: dict[str, Any] = {}
                    k = k.strip().strip("'\"")
                    v = v.strip()
                    if v:
                        item_dict[k] = _parse_yaml_scalar(v)
                        idx += 1
                    else:
                        child, idx = parse_block(idx + 1, ind + 2)
                        item_dict[k] = child
                    # Merge subsequent keys indented deeper than `- `
                    while idx < len(raw_lines) and raw_lines[idx][0] > ind:
                        sub_dict, idx = parse_block(idx, ind + 1)
                        if isinstance(sub_dict, dict):
                            item_dict.update(sub_dict)
                        else:
                            break
                    arr.append(item_dict)
                else:
                    arr.append(_parse_yaml_scalar(rest))
                    idx += 1
            return arr, idx

        mapping: dict[str, Any] = {}
        idx = start
        while idx < len(raw_lines):
            ind, content = raw_lines[idx]
            if ind < min_indent or ind != first_indent:
                break
            if content.startswith("- ") or content == "-":
                break
            # Split key: value respecting quoted keys (like '/api/users':)
            if content.startswith(("'", '"')):
                q = content[0]
                end_q = content.find(q, 1)
                if end_q == -1:
                    idx += 1
                    continue
                key = content[1:end_q]
                after = content[end_q + 1 :].lstrip()
                if not after.startswith(":"):
                    idx += 1
                    continue
                val_str = after[1:].strip()
            else:
                key, sep, val_str = content.partition(":")
                if not sep:
                    idx += 1
                    continue
                key = key.strip()
                val_str = val_str.strip()

            if val_str:
                mapping[key] = _parse_yaml_scalar(val_str)
                idx += 1
            else:
                if idx + 1 < len(raw_lines) and raw_lines[idx + 1][0] > ind:
                    child, idx = parse_block(idx + 1, raw_lines[idx + 1][0])
                    mapping[key] = child
                else:
                    mapping[key] = {}
                    idx += 1
        return mapping, idx

    parsed, _ = parse_block(0, raw_lines[0][0])
    return parsed


def _resolve_openapi_type(raw_type: Any, has_ref: bool) -> tuple[str, bool]:
    """Handle OpenAPI 3.0 string types and OpenAPI 3.1 list types like ['string', 'null']."""
    if isinstance(raw_type, list):
        nullable = any(t is None or str(t).lower() == "null" for t in raw_type)
        non_null = [str(t) for t in raw_type if t is not None and str(t).lower() != "null"]
        return (non_null[0] if non_null else "string"), nullable
    if isinstance(raw_type, str):
        return raw_type, False
    return ("object" if has_ref else "string"), False


def _merge_all_of(schema: dict[str, Any], all_schemas: dict[str, Any]) -> dict[str, Any]:
    """Flatten allOf / oneOf / anyOf into a single properties + required dict."""
    merged_props: dict[str, Any] = {}
    merged_req: set[str] = set()

    if isinstance(schema.get("properties"), dict):
        merged_props.update(schema["properties"])
    if isinstance(schema.get("required"), list):
        merged_req.update(str(r) for r in schema["required"])

    for sub in schema.get("allOf", []) if isinstance(schema.get("allOf"), list) else []:
        if not isinstance(sub, dict):
            continue
        if "$ref" in sub and isinstance(sub["$ref"], str):
            ref_name = sub["$ref"].rsplit("/", 1)[-1]
            target = all_schemas.get(ref_name)
            if isinstance(target, dict):
                sub = _merge_all_of(target, all_schemas)
        if isinstance(sub.get("properties"), dict):
            merged_props.update(sub["properties"])
        if isinstance(sub.get("required"), list):
            merged_req.update(str(r) for r in sub["required"])

    return {"properties": merged_props, "required": list(merged_req)}


def _schema_to_fields(schema: dict[str, Any], all_schemas: dict[str, Any]) -> dict[str, FieldSpec]:
    resolved = _merge_all_of(schema, all_schemas)
    fields: dict[str, FieldSpec] = {}
    props = resolved.get("properties", {})
    required = set(resolved.get("required", []))
    if not isinstance(props, dict):
        return fields

    for fname, fdef in props.items():
        if not isinstance(fdef, dict):
            continue

        # Handle oneOf / anyOf (e.g. [{type: string}, {type: null}])
        nullable_from_union = False
        for union_key in ("oneOf", "anyOf"):
            branches = fdef.get(union_key)
            if isinstance(branches, list) and branches:
                non_null_branches = [b for b in branches if isinstance(b, dict) and b.get("type") != "null"]
                if len(non_null_branches) < len(branches):
                    nullable_from_union = True
                if non_null_branches:
                    fdef = {**fdef, **non_null_branches[0]}
                break

        ref = fdef.get("$ref")
        ref_model = ref.rsplit("/", 1)[-1] if isinstance(ref, str) and "/" in ref else None
        ftype, nullable_from_type = _resolve_openapi_type(fdef.get("type"), bool(ref_model))
        items_type = None
        if ftype == "array" and isinstance(fdef.get("items"), dict):
            items_def = fdef["items"]
            if "$ref" in items_def and isinstance(items_def["$ref"], str):
                ref_model = items_def["$ref"].rsplit("/", 1)[-1]
                items_type = "object"
            else:
                items_type, _ = _resolve_openapi_type(items_def.get("type"), False)

        fields[fname] = FieldSpec(
            name=fname,
            field_type=ftype,
            optional=fname not in required,
            nullable=bool(fdef.get("nullable", False)) or nullable_from_type or nullable_from_union,
            items_type=items_type,
            ref_model=ref_model,
            enum_values=list(fdef.get("enum", [])) if isinstance(fdef.get("enum"), list) else [],
            example=fdef.get("example"),
        )
    return fields


def _extract_schema_ref(schema: dict[str, Any]) -> tuple[str | None, bool]:
    """Return (model_name, is_array) from an OpenAPI schema object."""
    if "$ref" in schema and isinstance(schema["$ref"], str):
        return schema["$ref"].rsplit("/", 1)[-1], False
    if schema.get("type") == "array":
        items = schema.get("items", {})
        if isinstance(items, dict) and isinstance(items.get("$ref"), str):
            return items["$ref"].rsplit("/", 1)[-1], True
        return None, True
    return None, False


def _extract_base_path(data: dict[str, Any]) -> str:
    """Extract basePath (Swagger 2.0) or servers[0].url path (OpenAPI 3.x)."""
    if isinstance(data.get("basePath"), str):
        bp = data["basePath"].strip()
        if bp and bp != "/":
            return "/" + bp.strip("/")
    servers = data.get("servers")
    if isinstance(servers, list) and servers and isinstance(servers[0], dict):
        srv_url = str(servers[0].get("url", "")).strip()
        if srv_url:
            if srv_url.startswith(("http://", "https://")):
                p = urlparse(srv_url).path.strip("/")
                if p:
                    return "/" + p
            elif srv_url.startswith("/") and srv_url != "/":
                return "/" + srv_url.strip("/")
    return ""


def _parse_openapi_dict(data: dict[str, Any], text: str, source_file: str) -> tuple[list[EndpointSpec], dict[str, ModelSpec]]:
    if "openapi" not in data and "swagger" not in data:
        return [], {}
    if not isinstance(data.get("paths"), dict):
        return [], {}

    raw_schemas = (data.get("components") or {}).get("schemas") or data.get("definitions") or {}
    if not isinstance(raw_schemas, dict):
        raw_schemas = {}

    comp_responses = (data.get("components") or {}).get("responses") or {}
    if not isinstance(comp_responses, dict):
        comp_responses = {}

    models: dict[str, ModelSpec] = {}
    for name, sdef in raw_schemas.items():
        if isinstance(sdef, dict):
            fields = _schema_to_fields(sdef, raw_schemas)
            if fields:
                models[str(name)] = ModelSpec(
                    name=str(name),
                    fields=fields,
                    source_file=source_file,
                    language="openapi",
                )

    base_path = _extract_base_path(data)
    global_security = bool(data.get("security"))
    endpoints: list[EndpointSpec] = []

    for raw_path, methods_obj in data["paths"].items():
        if not isinstance(methods_obj, dict):
            continue
        full_raw_path = (base_path + "/" + str(raw_path).lstrip("/")) if base_path else str(raw_path)
        norm_path, path_params, _ = normalize_url_to_path(full_raw_path)
        if not norm_path:
            continue

        # Locate approximate line number in source file
        pos = text.find(str(raw_path))
        path_line = line_number_at(text, pos) if pos != -1 else 1

        # Path-level parameters
        path_level_qparams: list[str] = []
        for param in methods_obj.get("parameters", []) if isinstance(methods_obj.get("parameters"), list) else []:
            if isinstance(param, dict) and param.get("in") == "query" and param.get("name"):
                path_level_qparams.append(str(param["name"]))

        for method_key, op_obj in methods_obj.items():
            method = str(method_key).upper()
            if method not in VALID_HTTP_METHODS or not isinstance(op_obj, dict):
                continue
            collection, is_item = infer_collection_name(norm_path)
            q_params = list(path_level_qparams)
            for param in op_obj.get("parameters", []) if isinstance(op_obj.get("parameters"), list) else []:
                if isinstance(param, dict) and param.get("in") == "query" and param.get("name"):
                    pname = str(param["name"])
                    if pname not in q_params:
                        q_params.append(pname)

            # Request body model
            request_model: str | None = None
            req_body = op_obj.get("requestBody")
            if isinstance(req_body, dict):
                rb_content = (req_body.get("content") or {}).get("application/json") or {}
                rb_schema = rb_content.get("schema") if isinstance(rb_content, dict) else None
                if isinstance(rb_schema, dict):
                    request_model, _ = _extract_schema_ref(rb_schema)
            else:
                # Swagger 2.0 body parameter
                for param in op_obj.get("parameters", []) if isinstance(op_obj.get("parameters"), list) else []:
                    if isinstance(param, dict) and param.get("in") == "body" and isinstance(param.get("schema"), dict):
                        request_model, _ = _extract_schema_ref(param["schema"])
                        break

            # Response model (supports $ref responses too)
            response_model: str | None = None
            is_collection = method == "GET" and not is_item
            responses = op_obj.get("responses") or {}
            ok_resp = responses.get("200") or responses.get("201") or responses.get(200) or responses.get(201) or {}
            if isinstance(ok_resp, dict) and isinstance(ok_resp.get("$ref"), str):
                ref_key = ok_resp["$ref"].rsplit("/", 1)[-1]
                ok_resp = comp_responses.get(ref_key, {})
            if isinstance(ok_resp, dict):
                content = (ok_resp.get("content") or {}).get("application/json") or {}
                schema = (content.get("schema") if isinstance(content, dict) else None) or ok_resp.get("schema") or {}
                if isinstance(schema, dict):
                    rm, is_arr = _extract_schema_ref(schema)
                    if rm:
                        response_model = rm
                        is_collection = is_arr
                    elif is_arr:
                        is_collection = True

            op_security = op_obj.get("security")
            requires_auth = bool(op_security) if op_security is not None else global_security

            endpoints.append(
                EndpointSpec(
                    method=method,
                    path=norm_path,
                    collection=collection,
                    is_collection=is_collection,
                    is_item=is_item,
                    path_params=path_params,
                    query_params=q_params,
                    request_model=request_model,
                    response_model=response_model,
                    requires_auth=requires_auth,
                    status_code=201 if method == "POST" else (204 if method == "DELETE" else 200),
                    source_file=source_file,
                    line_number=path_line,
                    ecosystem="openapi",
                )
            )

    return endpoints, models


def extract_openapi_json(text: str, source_file: str) -> tuple[list[EndpointSpec], dict[str, ModelSpec]]:
    """Extract endpoints and component schemas from OpenAPI 3.x or Swagger 2.0 JSON files."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return [], {}
    if not isinstance(data, dict):
        return [], {}
    return _parse_openapi_dict(data, text, source_file)


def extract_openapi_yaml(text: str, source_file: str) -> tuple[list[EndpointSpec], dict[str, ModelSpec]]:
    """Extract endpoints and component schemas from OpenAPI 3.x or Swagger 2.0 YAML files."""
    if "openapi:" not in text and "swagger:" not in text:
        return [], {}
    try:
        data = _load_minimal_yaml(text)
    except Exception:
        return [], {}
    if not isinstance(data, dict):
        return [], {}
    return _parse_openapi_dict(data, text, source_file)
