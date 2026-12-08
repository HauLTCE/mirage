"""Multi-threaded stateful HTTP & GraphQL mock server for Mirage."""

from __future__ import annotations

import hmac
import json
import random
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socketserver
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from .exporter import build_openapi_spec
from .extractors.graphql import parse_graphql_operations
from .models import EndpointSpec, FieldSpec, MirageConfig, RouteOverride, ScanResult
from .store import DuplicateIDError, StateStore
from .synthesizer import DataSynthesizer

_INLINE_PARAM_RE = re.compile(r":([A-Za-z_][A-Za-z0-9_]*)")
_RPC_ACTION_SEGMENTS = {
    "login", "logout", "signin", "signout", "signup", "register", "refresh",
    "verify", "reset", "cancel", "approve", "reject", "archive", "restore",
    "publish", "unpublish", "activate", "deactivate", "complete", "submit",
    "sync", "trigger", "export", "import", "search",
}


def _compile_route_pattern(path: str) -> re.Pattern[str]:
    """
    Compile a route like /api/users/:id or /api/users/user-:id into a regex capturing unique named groups.
    Automatically deduplicates repeated parameter names so re.compile never crashes.
    """
    parts = [p for p in path.strip("/").split("/") if p]
    if not parts:
        return re.compile("^/$")

    seen_names: set[str] = set()
    regex_parts: list[str] = []

    def _next_group_name(raw_name: str) -> str:
        base = re.sub(r"[^A-Za-z0-9_]", "", raw_name) or "id"
        if base[0].isdigit():
            base = f"p_{base}"
        cand = base
        idx = 2
        while cand in seen_names:
            cand = f"{base}_{idx}"
            idx += 1
        seen_names.add(cand)
        return cand

    for part in parts:
        if part.startswith(":") and len(part) > 1 and _INLINE_PARAM_RE.fullmatch(part):
            gname = _next_group_name(part[1:])
            regex_parts.append(f"(?P<{gname}>[^/]+)")
        elif ":" in part and _INLINE_PARAM_RE.search(part):
            # Inline parameter inside segment, e.g. user-:id
            buf: list[str] = []
            last = 0
            for m in _INLINE_PARAM_RE.finditer(part):
                buf.append(re.escape(part[last : m.start()]))
                gname = _next_group_name(m.group(1))
                buf.append(f"(?P<{gname}>[^/]+)")
                last = m.end()
            buf.append(re.escape(part[last:]))
            regex_parts.append("".join(buf))
        else:
            regex_parts.append(re.escape(part))
    return re.compile("^/" + "/".join(regex_parts) + "/?$")


def _route_sort_key(path: str) -> tuple[int, int, int]:
    """Rank routes by fewer dynamic params, then more static segments, then longer path."""
    segs = [s for s in path.strip("/").split("/") if s]
    param_count = sum(1 for s in segs if ":" in s)
    static_count = len(segs) - param_count
    return (param_count, -static_count, -len(path))


def _is_loopback(addr: str) -> bool:
    return addr in {"127.0.0.1", "::1", "localhost"} or addr.startswith("127.")


class _MirageRuntime:
    """Shared state and routing table passed to each HTTP request handler."""

    def __init__(
        self,
        scan_result: ScanResult,
        config: MirageConfig,
        store: StateStore,
        quiet: bool = False,
        log_fn: Callable[[str], None] | None = None,
    ) -> None:
        self.scan_result = scan_result
        self.config = config
        self.store = store
        self.quiet = quiet
        self.log_fn = log_fn or (lambda msg: print(msg, file=sys.stdout, flush=True))
        self._chaos_rng = random.Random(config.seed + 999)  # noqa: S311 - deterministic chaos simulation
        self._chaos_lock = threading.Lock()
        self._gql_synth = DataSynthesizer(seed=config.seed + 1337)
        self._gql_synth_lock = threading.Lock()

        # Compile override routes (static segments prioritized before parameterized routes)
        self.override_routes: list[tuple[RouteOverride, re.Pattern[str]]] = [
            (r, _compile_route_pattern(r.path))
            for r in sorted(config.routes, key=lambda x: _route_sort_key(x.path))
        ]

        # Compile scanned endpoints (most specific routes first)
        self.compiled_endpoints: list[tuple[EndpointSpec, re.Pattern[str]]] = [
            (ep, _compile_route_pattern(ep.path))
            for ep in sorted(scan_result.endpoints, key=lambda x: _route_sort_key(x.path))
        ]

        # Map collection prefixes & auth inheritance so sibling CRUD works seamlessly
        self.collection_models: dict[str, str | None] = {}
        self.collection_auth: dict[str, bool] = {}
        self.known_collection_paths: dict[str, str] = {}
        for ep in scan_result.endpoints:
            if ep.collection:
                if ep.collection not in self.collection_models or (
                    ep.response_model and not self.collection_models[ep.collection]
                ):
                    self.collection_models[ep.collection] = ep.response_model
                if ep.requires_auth:
                    self.collection_auth[ep.collection] = True
                base_col_path = re.sub(r"/:[^/]+$", "", ep.path)
                if ":" not in base_col_path:
                    self.known_collection_paths[base_col_path] = ep.collection

    def log(self, method: str, path: str, status: int, elapsed_ms: float) -> None:
        if not self.quiet:
            self.log_fn(f"  {method:<7} {path:<42} -> {status} ({elapsed_ms:.1f}ms)")

    def should_inject_chaos_error(self) -> bool:
        if self.config.error_rate <= 0:
            return False
        with self._chaos_lock:
            return self._chaos_rng.random() < self.config.error_rate

    def check_auth(self, headers: Any, endpoint_requires_auth: bool = False) -> bool:
        if not self.config.require_auth and not endpoint_requires_auth:
            return True
        auth_header = (headers.get("Authorization") or "").strip()
        api_key = (headers.get("X-API-Key") or "").strip()

        # Extract Bearer token case-insensitively (RFC 6750)
        bearer_token = ""
        if len(auth_header) >= 7 and auth_header[:6].lower() == "bearer" and auth_header[6].isspace():
            bearer_token = auth_header[6:].strip()

        if self.config.auth_token:
            expected = self.config.auth_token
            return (
                (bool(bearer_token) and hmac.compare_digest(bearer_token, expected))
                or (bool(auth_header) and hmac.compare_digest(auth_header, expected))
                or (bool(api_key) and hmac.compare_digest(api_key, expected))
            )
        return bool(auth_header or api_key)

    def match_override(self, method: str, path: str) -> tuple[RouteOverride, dict[str, str]] | None:
        for ov, pat in self.override_routes:
            if ov.method == method or ov.method == "*":
                m = pat.match(path)
                if m:
                    return ov, m.groupdict()
        return None

    def match_endpoint(self, method: str, path: str) -> tuple[EndpointSpec, dict[str, str]] | None:
        for ep, pat in self.compiled_endpoints:
            if ep.method == method or (method == "HEAD" and ep.method == "GET"):
                m = pat.match(path)
                if m:
                    return ep, m.groupdict()
        return None

    def match_sibling_crud(self, path: str) -> tuple[str, str | None, str | None, bool] | None:
        """
        If /api/users was discovered via GET, also allow POST /api/users,
        GET/PUT/PATCH/DELETE /api/users/:id seamlessly (inheriting collection auth).
        Returns (collection, item_id_or_None, model_name_or_None, requires_auth).
        """
        clean = path.rstrip("/") or "/"
        if clean in self.known_collection_paths:
            col = self.known_collection_paths[clean]
            return col, None, self.collection_models.get(col), self.collection_auth.get(col, False)
        if "/" in clean[1:]:
            parent, item_id = clean.rsplit("/", 1)
            if parent in self.known_collection_paths:
                col = self.known_collection_paths[parent]
                return col, item_id, self.collection_models.get(col), self.collection_auth.get(col, False)
        return None

    def _synthesize_gql_field(self, field_name: str, sub_sel: dict[str, Any] | None) -> Any:
        if sub_sel:
            return {k: self._synthesize_gql_field(k, v) for k, v in sub_sel.items()}
        with self._gql_synth_lock:
            return self._gql_synth.generate_field_value(
                FieldSpec(name=field_name, field_type="string"),
                self.scan_result.models,
                record_index=1,
            )

    def _project_gql(self, record: dict[str, Any], sel_tree: dict[str, Any]) -> dict[str, Any]:
        if not sel_tree:
            return record
        projected: dict[str, Any] = {}
        for fname, sub_sel in sel_tree.items():
            if fname in record:
                val = record[fname]
                if sub_sel and isinstance(val, dict):
                    projected[fname] = self._project_gql(val, sub_sel)
                elif sub_sel and isinstance(val, list):
                    projected[fname] = [
                        self._project_gql(item, sub_sel) if isinstance(item, dict) else item
                        for item in val
                    ]
                else:
                    projected[fname] = val
            else:
                projected[fname] = self._synthesize_gql_field(fname, sub_sel)
        return projected

    def handle_graphql(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        query_text = str(payload.get("query", ""))
        variables = payload.get("variables") or {}
        operation_name = payload.get("operationName")
        if not isinstance(variables, dict):
            variables = {}

        if not query_text.strip():
            return 400, {"errors": [{"message": "Missing GraphQL query"}]}

        ops = parse_graphql_operations(query_text)
        if not ops:
            return 400, {"errors": [{"message": "Could not parse GraphQL operation"}]}

        chosen = ops[0]
        if operation_name:
            matched_op = next((op for op in ops if op["name"] == operation_name), None)
            if matched_op is None:
                return 400, {"errors": [{"message": f"Unknown operationName '{operation_name}'"}]}
            chosen = matched_op

        op_type = chosen["op_type"]
        root_field = chosen["root_field"]
        root_alias = chosen["root_alias"]
        inline_args: dict[str, Any] = chosen["inline_args"]
        sel_tree: dict[str, Any] = chosen["selection_tree"]
        low_root = root_field.lower()

        # Merge inline args with variables (inline args fill gaps; explicit variables take precedence)
        effective_args = {**inline_args, **variables}

        # Infer collection name from root field without copying the entire store
        col = re.sub(r"^(?:get|list|fetch|create|add|update|edit|patch|delete|remove)", "", low_root) or low_root
        matched_col = col
        for existing in self.store.collection_names():
            if existing == col or existing == f"{col}s" or existing.rstrip("s") == col.rstrip("s"):
                matched_col = existing
                break

        model_name = self.collection_models.get(matched_col)

        if op_type == "mutation":
            if low_root.startswith(("delete", "remove")):
                raw_id = effective_args.get("id")
                if raw_id is None or str(raw_id) == "":
                    return 200, {"data": {root_alias: None}, "errors": [{"message": "Missing required argument 'id'"}]}
                target_id = str(raw_id)
                deleted = self.store.delete_item(matched_col, target_id, model_name=model_name)
                return 200, {"data": {root_alias: {"id": target_id, "deleted": deleted}}}

            if low_root.startswith(("update", "edit", "patch")):
                raw_id = effective_args.get("id")
                if raw_id is None and isinstance(variables.get("input"), dict):
                    raw_id = variables["input"].get("id")
                if raw_id is None or str(raw_id) == "":
                    return 200, {"data": {root_alias: None}, "errors": [{"message": "Missing required argument 'id'"}]}
                target_id = str(raw_id)
                if isinstance(variables.get("input"), dict):
                    patch_data = variables["input"]
                else:
                    patch_data = {k: v for k, v in effective_args.items() if k != "id"}
                updated = self.store.patch_item(matched_col, target_id, patch_data, model_name=model_name)
                if updated is None:
                    return 200, {"data": {root_alias: None}, "errors": [{"message": "Record not found"}]}
                return 200, {"data": {root_alias: self._project_gql(updated, sel_tree)}}

            if isinstance(variables.get("input"), dict):
                create_data = variables["input"]
            else:
                # Only pass scalar/object args explicitly referenced by the operation's declared vars or inline args
                allowed_keys = set(chosen["variables"].keys()) | set(inline_args.keys())
                create_data = {k: v for k, v in effective_args.items() if not allowed_keys or k in allowed_keys}
            try:
                created = self.store.create_item(matched_col, create_data, model_name=model_name)
            except DuplicateIDError as exc:
                return 200, {"data": {root_alias: None}, "errors": [{"message": str(exc)}]}
            return 200, {"data": {root_alias: self._project_gql(created, sel_tree)}}

        # Query
        if "id" in effective_args:
            item = self.store.get_item(matched_col, str(effective_args["id"]), model_name=model_name)
            return 200, {"data": {root_alias: self._project_gql(item, sel_tree) if item else None}}

        items, _ = self.store.list_items(matched_col, model_name=model_name)
        if low_root.endswith("s") or low_root.startswith(("list", "all")):
            return 200, {"data": {root_alias: [self._project_gql(r, sel_tree) for r in items]}}
        return 200, {"data": {root_alias: self._project_gql(items[0], sel_tree) if items else None}}


def _make_handler(runtime: _MirageRuntime) -> type[BaseHTTPRequestHandler]:
    class MirageRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_cors_headers(self) -> None:
            if not runtime.config.cors:
                return
            self.send_header("Access-Control-Allow-Origin", runtime.config.cors_origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS, HEAD")
            req_headers = self.headers.get("Access-Control-Request-Headers")
            allow_headers = req_headers if req_headers else "Content-Type, Authorization, X-API-Key, X-Requested-With"
            self.send_header("Access-Control-Allow-Headers", allow_headers)
            self.send_header("Access-Control-Expose-Headers", "X-Total-Count, X-Mirage-Simulated")
            if runtime.config.cors_origin != "*":
                self.send_header("Access-Control-Allow-Credentials", "true")
                self.send_header("Vary", "Origin")

        def _send_json(
            self,
            status: int,
            payload: Any,
            extra_headers: dict[str, str] | None = None,
            method: str = "GET",
        ) -> None:
            extras = dict(extra_headers or {})
            lower_keys = {k.lower(): k for k in extras}
            custom_ct = extras.get(lower_keys["content-type"]) if "content-type" in lower_keys else None

            if status == 204:
                body = b""
            elif custom_ct and "json" not in custom_ct.lower() and isinstance(payload, (str, bytes)):
                body = payload if isinstance(payload, bytes) else payload.encode("utf-8")
            else:
                body = json.dumps(payload, indent=2).encode("utf-8")

            self.send_response(status)
            self._send_cors_headers()
            self.send_header("X-Mirage-Simulated", "true")
            if status != 204 and not custom_ct:
                self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for k, v in extras.items():
                self.send_header(k, v)
            self.end_headers()
            # RFC 9110: HEAD must send the GET Content-Length, but omit the body bytes
            if body and method != "HEAD":
                self.wfile.write(body)

        def _read_raw_body(self) -> tuple[bytes | None, int]:
            """Read request body honoring Content-Length, Transfer-Encoding: chunked, and max_body_bytes."""
            max_bytes = runtime.config.max_body_bytes
            te = (self.headers.get("Transfer-Encoding") or "").lower()
            if "chunked" in te:
                chunks: list[bytes] = []
                total = 0
                while True:
                    size_line = self.rfile.readline(64).strip()
                    if not size_line:
                        break
                    try:
                        chunk_size = int(size_line.split(b";", 1)[0], 16)
                    except ValueError:
                        return None, 400
                    if chunk_size == 0:
                        self.rfile.readline(64)
                        break
                    total += chunk_size
                    if total > max_bytes:
                        return None, 413
                    chunks.append(self.rfile.read(chunk_size))
                    self.rfile.readline(2)  # trailing CRLF
                return b"".join(chunks), 200

            length_str = self.headers.get("Content-Length", "0")
            try:
                length = int(length_str)
            except ValueError:
                return None, 400
            if length < 0:
                return None, 400
            if length > max_bytes:
                return None, 413
            if length == 0:
                return b"", 200
            return self.rfile.read(length), 200

        def _read_request_body(self) -> tuple[Any, int]:
            """Parse JSON or application/x-www-form-urlencoded body. Returns (parsed, status_code)."""
            raw, code = self._read_raw_body()
            if code != 200 or raw is None:
                return None, code
            if not raw.strip():
                return {}, 200

            ct = (self.headers.get("Content-Type") or "").lower()
            if "application/x-www-form-urlencoded" in ct:
                try:
                    decoded = raw.decode("utf-8")
                    parsed_form = parse_qs(decoded, keep_blank_values=True)
                    return {k: (v[0] if len(v) == 1 else v) for k, v in parsed_form.items()}, 200
                except UnicodeDecodeError:
                    return None, 400

            try:
                return json.loads(raw.decode("utf-8")), 200
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None, 400

        def _handle(self, method: str) -> None:
            t0 = time.perf_counter()
            parsed = urlparse(self.path)
            path = unquote(parsed.path or "/")
            query = parse_qs(parsed.query)

            # CORS preflight
            if method == "OPTIONS":
                self._send_json(204, None, method=method)
                runtime.log(method, path, 204, (time.perf_counter() - t0) * 1000)
                return

            # Mirage built-in admin / inspection endpoints
            if path.startswith("/__mirage"):
                client_ip = self.client_address[0] if self.client_address else "127.0.0.1"
                if not runtime.config.allow_admin_remote and not _is_loopback(client_ip):
                    self._send_json(403, {"error": "Admin endpoints are restricted to localhost"}, method=method)
                    runtime.log(method, path, 403, (time.perf_counter() - t0) * 1000)
                    return
                if runtime.config.require_auth and not runtime.check_auth(self.headers, endpoint_requires_auth=True):
                    self._send_json(401, {"error": "Unauthorized"}, method=method)
                    runtime.log(method, path, 401, (time.perf_counter() - t0) * 1000)
                    return
                status = self._handle_admin(method, path)
                runtime.log(method, path, status, (time.perf_counter() - t0) * 1000)
                return

            # 1. Custom mirage.json route overrides (evaluated before global chaos so overrides stay deterministic)
            ov_match = runtime.match_override(method, path)
            if ov_match:
                ov, _ = ov_match
                ov_auth = runtime.config.require_auth if ov.requires_auth is None else ov.requires_auth
                if ov_auth and not runtime.check_auth(self.headers, endpoint_requires_auth=True):
                    self._send_json(401, {"error": "Unauthorized"}, method=method)
                    runtime.log(method, path, 401, (time.perf_counter() - t0) * 1000)
                    return
                effective_delay = ov.delay_ms if ov.delay_ms > 0 else runtime.config.delay_ms
                if effective_delay > 0:
                    time.sleep(effective_delay / 1000.0)
                self._send_json(ov.status, ov.response, extra_headers=ov.headers, method=method)
                runtime.log(method, path, ov.status, (time.perf_counter() - t0) * 1000)
                return

            # Optional global delay
            if runtime.config.delay_ms > 0:
                time.sleep(runtime.config.delay_ms / 1000.0)

            # Optional chaos error simulation (thread-safe)
            if runtime.should_inject_chaos_error():
                self._send_json(503, {"error": "Simulated transient error", "mirage": True}, method=method)
                runtime.log(method, path, 503, (time.perf_counter() - t0) * 1000)
                return

            # 2. GraphQL endpoint (POST and GET)
            if path.rstrip("/") == runtime.config.graphql_endpoint.rstrip("/") and method in {"POST", "GET"}:
                if not runtime.check_auth(self.headers, endpoint_requires_auth=False):
                    self._send_json(401, {"error": "Unauthorized"}, method=method)
                    runtime.log(method, path, 401, (time.perf_counter() - t0) * 1000)
                    return
                if method == "GET":
                    gql_q = (query.get("query") or [""])[0]
                    vars_raw = (query.get("variables") or [None])[0]
                    op_name = (query.get("operationName") or [None])[0]
                    gql_vars: dict[str, Any] = {}
                    if vars_raw:
                        try:
                            parsed_vars = json.loads(vars_raw)
                            if isinstance(parsed_vars, dict):
                                gql_vars = parsed_vars
                        except json.JSONDecodeError:
                            self._send_json(400, {"error": "Invalid JSON in variables query parameter"}, method=method)
                            runtime.log(method, path, 400, (time.perf_counter() - t0) * 1000)
                            return
                    body: Any = {"query": gql_q, "variables": gql_vars, "operationName": op_name}
                else:
                    body, code = self._read_request_body()
                    if code != 200 or not isinstance(body, dict):
                        err_msg = "Payload too large" if code == 413 else "Invalid JSON body"
                        self._send_json(code if code != 200 else 400, {"error": err_msg}, method=method)
                        runtime.log(method, path, code if code != 200 else 400, (time.perf_counter() - t0) * 1000)
                        return
                status, gql_resp = runtime.handle_graphql(body)
                self._send_json(status, gql_resp, method=method)
                runtime.log(method, path, status, (time.perf_counter() - t0) * 1000)
                return

            # 3. Matched discovered REST endpoint
            ep_match = runtime.match_endpoint(method, path)
            if ep_match:
                ep, params = ep_match
                if not runtime.check_auth(self.headers, endpoint_requires_auth=ep.requires_auth):
                    self._send_json(401, {"error": "Unauthorized"}, method=method)
                    runtime.log(method, path, 401, (time.perf_counter() - t0) * 1000)
                    return

                if ep.static_response is not None:
                    self._send_json(ep.status_code, ep.static_response, extra_headers=ep.headers, method=method)
                    runtime.log(method, path, ep.status_code, (time.perf_counter() - t0) * 1000)
                    return

                item_id = None
                parent_filters: dict[str, str] = {}
                if params:
                    param_items = list(params.items())
                    if ep.is_item:
                        item_id = param_items[-1][1]
                        parent_filters = dict(param_items[:-1])
                    else:
                        parent_filters = dict(param_items)

                # Handle RPC/action POST endpoints (e.g. POST /api/auth/login or POST /api/orders/:id/cancel)
                last_seg = path.rstrip("/").rsplit("/", 1)[-1].lower()
                if method == "POST" and last_seg in _RPC_ACTION_SEGMENTS:
                    body, code = self._read_request_body()
                    if code != 200 or not isinstance(body, dict):
                        err_msg = "Payload too large" if code == 413 else "Expected a JSON object body"
                        self._send_json(code if code != 200 else 400, {"error": err_msg}, method=method)
                        runtime.log(method, path, code if code != 200 else 400, (time.perf_counter() - t0) * 1000)
                        return
                    action_resp: dict[str, Any] = {"ok": True, "action": last_seg}
                    if last_seg in {"login", "signin", "refresh"}:
                        action_resp["token"] = runtime.config.auth_token or "mirage_dev_token"
                    if parent_filters:
                        action_resp.update(parent_filters)
                    self._send_json(200, action_resp, extra_headers=ep.headers, method=method)
                    runtime.log(method, path, 200, (time.perf_counter() - t0) * 1000)
                    return

                status = self._execute_crud(
                    method=method,
                    collection=ep.collection,
                    item_id=item_id,
                    model_name=ep.response_model,
                    is_collection=ep.is_collection,
                    query=query,
                    default_status=ep.status_code,
                    parent_filters=parent_filters,
                    extra_headers=ep.headers,
                )
                runtime.log(method, path, status, (time.perf_counter() - t0) * 1000)
                return

            # 4. Sibling CRUD on discovered collections
            sib = runtime.match_sibling_crud(path)
            if sib:
                col, item_id, model_name, col_requires_auth = sib
                if not runtime.check_auth(self.headers, endpoint_requires_auth=col_requires_auth):
                    self._send_json(401, {"error": "Unauthorized"}, method=method)
                    runtime.log(method, path, 401, (time.perf_counter() - t0) * 1000)
                    return
                status = self._execute_crud(
                    method=method,
                    collection=col,
                    item_id=item_id,
                    model_name=model_name,
                    is_collection=(method in {"GET", "HEAD"} and item_id is None),
                    query=query,
                )
                runtime.log(method, path, status, (time.perf_counter() - t0) * 1000)
                return

            # 5. Not found
            self._send_json(
                404,
                {
                    "error": "Route not found",
                    "method": method,
                    "path": path,
                    "hint": "Inspect /__mirage/routes to see all active simulated endpoints.",
                },
                method=method,
            )
            runtime.log(method, path, 404, (time.perf_counter() - t0) * 1000)

        def _handle_admin(self, method: str, path: str) -> int:
            clean = path.rstrip("/")
            if clean == "/__mirage/health" and method in {"GET", "HEAD"}:
                self._send_json(200, {"status": "ok", "endpoints": len(runtime.scan_result.endpoints)}, method=method)
                return 200
            if clean == "/__mirage/routes" and method in {"GET", "HEAD"}:
                self._send_json(
                    200,
                    {
                        "endpoints": [ep.to_dict() for ep in runtime.scan_result.endpoints],
                        "graphql_endpoint": runtime.config.graphql_endpoint,
                        "graphql_ops": [op.to_dict() for op in runtime.scan_result.graphql_ops],
                        "overrides": [
                            {"method": r.method, "path": r.path, "status": r.status}
                            for r in runtime.config.routes
                        ],
                    },
                    method=method,
                )
                return 200
            if clean == "/__mirage/state" and method in {"GET", "HEAD"}:
                self._send_json(200, runtime.store.snapshot(), method=method)
                return 200
            if clean == "/__mirage/reset" and method == "POST":
                runtime.store.reset()
                self._send_json(200, {"status": "reset", "collections": runtime.store.collection_names()}, method=method)
                return 200
            if clean == "/__mirage/openapi.json" and method in {"GET", "HEAD"}:
                self._send_json(
                    200,
                    build_openapi_spec(runtime.scan_result, config=runtime.config),
                    method=method,
                )
                return 200
            self._send_json(404, {"error": "Unknown admin endpoint"}, method=method)
            return 404

        def _execute_crud(
            self,
            method: str,
            collection: str,
            item_id: str | None,
            model_name: str | None,
            is_collection: bool,
            query: dict[str, list[str]],
            default_status: int | None = None,
            parent_filters: dict[str, str] | None = None,
            extra_headers: dict[str, str] | None = None,
        ) -> int:
            base_headers = dict(extra_headers or {})
            if method in {"GET", "HEAD"}:
                if item_id is not None:
                    item = runtime.store.get_item(collection, item_id, model_name=model_name)
                    if item is None:
                        self._send_json(404, {"error": f"{collection} item '{item_id}' not found"}, method=method)
                        return 404
                    self._send_json(200, item, extra_headers=base_headers, method=method)
                    return 200

                # Apply parent-resource scoping if the collection records carry that foreign key
                effective_query = dict(query)
                if parent_filters:
                    sample_rows = runtime.store.ensure_collection(collection, model_name=model_name)
                    for pk, pv in parent_filters.items():
                        if sample_rows and any(pk in r for r in sample_rows) and pk not in effective_query:
                            effective_query[pk] = [pv]

                items, total = runtime.store.list_items(collection, query=effective_query, model_name=model_name)
                if not is_collection:
                    if items:
                        self._send_json(200, items[0], extra_headers=base_headers, method=method)
                        return 200
                    self._send_json(404, {"error": f"No {collection} record found"}, method=method)
                    return 404
                base_headers["X-Total-Count"] = str(total)
                self._send_json(200, items, extra_headers=base_headers, method=method)
                return 200

            if method == "POST":
                body, code = self._read_request_body()
                if code != 200 or not isinstance(body, dict):
                    err_msg = "Payload too large" if code == 413 else "Expected a JSON object body"
                    self._send_json(code if code != 200 else 400, {"error": err_msg}, method=method)
                    return code if code != 200 else 400
                if parent_filters:
                    for pk, pv in parent_filters.items():
                        body.setdefault(pk, int(pv) if pv.isdigit() else pv)
                try:
                    created = runtime.store.create_item(collection, body, model_name=model_name)
                except DuplicateIDError as exc:
                    self._send_json(409, {"error": str(exc)}, method=method)
                    return 409
                status = default_status if default_status in (200, 201) else 201
                self._send_json(status, created, extra_headers=base_headers, method=method)
                return status

            if method == "PUT":
                if item_id is None:
                    self._send_json(400, {"error": "PUT requires an item ID in the path"}, method=method)
                    return 400
                body, code = self._read_request_body()
                if code != 200 or not isinstance(body, dict):
                    err_msg = "Payload too large" if code == 413 else "Expected a JSON object body"
                    self._send_json(code if code != 200 else 400, {"error": err_msg}, method=method)
                    return code if code != 200 else 400
                updated = runtime.store.replace_item(collection, item_id, body, model_name=model_name)
                if updated is None:
                    self._send_json(404, {"error": f"{collection} item '{item_id}' not found"}, method=method)
                    return 404
                self._send_json(200, updated, extra_headers=base_headers, method=method)
                return 200

            if method == "PATCH":
                if item_id is None:
                    self._send_json(400, {"error": "PATCH requires an item ID in the path"}, method=method)
                    return 400
                body, code = self._read_request_body()
                if code != 200 or not isinstance(body, dict):
                    err_msg = "Payload too large" if code == 413 else "Expected a JSON object body"
                    self._send_json(code if code != 200 else 400, {"error": err_msg}, method=method)
                    return code if code != 200 else 400
                updated = runtime.store.patch_item(collection, item_id, body, model_name=model_name)
                if updated is None:
                    self._send_json(404, {"error": f"{collection} item '{item_id}' not found"}, method=method)
                    return 404
                self._send_json(200, updated, extra_headers=base_headers, method=method)
                return 200

            if method == "DELETE":
                if item_id is None:
                    self._send_json(400, {"error": "DELETE requires an item ID in the path"}, method=method)
                    return 400
                deleted = runtime.store.delete_item(collection, item_id, model_name=model_name)
                if not deleted:
                    self._send_json(404, {"error": f"{collection} item '{item_id}' not found"}, method=method)
                    return 404
                self._send_json(204, None, extra_headers=base_headers, method=method)
                return 204

            self._send_json(405, {"error": f"Method {method} not allowed"}, method=method)
            return 405

        def do_GET(self) -> None:  # noqa: N802
            self._handle("GET")

        def do_HEAD(self) -> None:  # noqa: N802
            self._handle("HEAD")

        def do_POST(self) -> None:  # noqa: N802
            self._handle("POST")

        def do_PUT(self) -> None:  # noqa: N802
            self._handle("PUT")

        def do_PATCH(self) -> None:  # noqa: N802
            self._handle("PATCH")

        def do_DELETE(self) -> None:  # noqa: N802
            self._handle("DELETE")

        def do_OPTIONS(self) -> None:  # noqa: N802
            self._handle("OPTIONS")

    return MirageRequestHandler


class _FastThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that skips slow reverse-DNS socket.getfqdn() on bind."""

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)


class MirageServer:
    """Lifecycle wrapper around ThreadingHTTPServer for both CLI and Python API usage."""

    def __init__(
        self,
        scan_result: ScanResult,
        config: MirageConfig | None = None,
        quiet: bool = False,
        log_fn: Callable[[str], None] | None = None,
    ) -> None:
        self.scan_result = scan_result
        self.config = config or MirageConfig()
        self.store = StateStore(
            scan_result=scan_result,
            seed=self.config.seed,
            initial_count=self.config.initial_count,
            seed_data=self.config.seed_data,
            default_page_limit=self.config.default_page_limit,
        )
        self.runtime = _MirageRuntime(
            scan_result=scan_result,
            config=self.config,
            store=self.store,
            quiet=quiet,
            log_fn=log_fn,
        )
        handler_cls = _make_handler(self.runtime)
        self._httpd = _FastThreadingHTTPServer((self.config.host, self.config.port), handler_cls)
        self._httpd.daemon_threads = True
        self._thread: threading.Thread | None = None
        self._serving = False

    @property
    def host(self) -> str:
        return str(self._httpd.server_address[0])

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> "MirageServer":
        """Start the server in a background daemon thread."""
        if self._thread is None or not self._thread.is_alive():
            self._serving = True
            self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
            self._thread.start()
        return self

    def serve_forever(self) -> None:
        """Block and serve HTTP requests until interrupted."""
        self._serving = True
        try:
            self._httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            self._serving = False
            self._httpd.server_close()

    def stop(self) -> None:
        """Gracefully shut down the HTTP server."""
        if self._serving:
            self._serving = False
            self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def __enter__(self) -> "MirageServer":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()
