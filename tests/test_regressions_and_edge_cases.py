"""Comprehensive regression and edge-case test suite covering all 100+ fixes."""

from __future__ import annotations

import http.client
import io
import json
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

import mirage
from mirage import create_server
from mirage.cli import main as cli_main
from mirage.config import load_config, write_default_config
from mirage.exporter import build_openapi_spec, export_markdown, export_seed
from mirage.extractors.backend_clients import extract_csharp, extract_go, extract_python, extract_rust
from mirage.extractors.common import (
    normalize_type_name,
    normalize_url_to_path,
    singularize,
    strip_comments,
)
from mirage.extractors.graphql import extract_graphql
from mirage.extractors.htmx import extract_htmx
from mirage.extractors.js_ts import extract_js_ts
from mirage.extractors.mobile import extract_dart, extract_kotlin_java, extract_swift
from mirage.extractors.openapi import extract_openapi_json, extract_openapi_yaml
from mirage.models import EndpointSpec, FieldSpec, MirageConfig, ModelSpec, RouteOverride, ScanResult
from mirage.scanner import scan_project
from mirage.server import MirageServer, _compile_route_pattern
from mirage.store import DuplicateIDError, StateStore
from mirage.synthesizer import DataSynthesizer


def _req(
    url: str,
    method: str = "GET",
    body: Any = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], Any]:
    data = None
    req_headers = dict(headers or {})
    if body is not None:
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        elif isinstance(body, bytes):
            data = body
        else:
            data = str(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            raw = resp.read().decode("utf-8")
            try:
                parsed = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                parsed = raw
            return resp.status, dict(resp.headers.items()), parsed
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = raw
        return err.code, dict(err.headers.items()), parsed


class TestCommonAndTypes(unittest.TestCase):
    def test_duplicate_numeric_segments_produce_unique_params_and_compile(self) -> None:
        path, params, _ = normalize_url_to_path("/api/users/42/posts/99")
        self.assertEqual(len(params), len(set(params)))
        pat = _compile_route_pattern(path)
        m = pat.match("/api/users/10/posts/20")
        self.assertIsNotNone(m)

    def test_compile_route_pattern_deduplicates_explicit_duplicate_param(self) -> None:
        pat = _compile_route_pattern("/api/users/:id/posts/:id")
        m = pat.match("/api/users/1/posts/2")
        self.assertIsNotNone(m)
        self.assertEqual(m.groupdict(), {"id": "1", "id_2": "2"})

    def test_year_segment_not_rewritten_to_id(self) -> None:
        path, params, _ = normalize_url_to_path("/api/2026/reports")
        self.assertEqual(path, "/api/2026/reports")
        self.assertEqual(params, [])

    def test_partial_segment_interpolation_preserved(self) -> None:
        path, params, _ = normalize_url_to_path("/api/users/user-${id}")
        self.assertEqual(path, "/api/users/user-:id")
        self.assertEqual(params, ["id"])
        pat = _compile_route_pattern(path)
        m = pat.match("/api/users/user-99")
        self.assertIsNotNone(m)
        self.assertEqual(m.group("id"), "99")

    def test_non_api_third_party_hosts_rejected(self) -> None:
        self.assertEqual(normalize_url_to_path("https://fonts.googleapis.com/css2?family=Inter"), (None, [], []))
        self.assertEqual(normalize_url_to_path("https://cdn.jsdelivr.net/npm/pkg"), (None, [], []))
        self.assertEqual(normalize_url_to_path("https://example.com/"), (None, [], []))

    def test_base_url_server_env_stripped_and_bare_segment_allowed(self) -> None:
        path, params, _ = normalize_url_to_path("${SERVER}/users/${id}")
        self.assertEqual(path, "/users/:id")
        self.assertEqual(params, ["id"])
        bare, _, _ = normalize_url_to_path("products", allow_bare_segment=True)
        self.assertEqual(bare, "/products")

    def test_normalize_type_name_python_rust_go_ts(self) -> None:
        self.assertEqual(normalize_type_name("list[User]"), ("array", "object", "User"))
        self.assertEqual(normalize_type_name("Optional[User]"), ("object", None, "User"))
        self.assertEqual(normalize_type_name("dict[str, int]"), ("object", None, None))
        self.assertEqual(normalize_type_name("int | None"), ("integer", None, None))
        self.assertEqual(normalize_type_name("null | User"), ("object", None, "User"))
        self.assertEqual(normalize_type_name("Option<i64>"), ("integer", None, None))
        self.assertEqual(normalize_type_name("Result<User, Error>"), ("object", None, "User"))
        self.assertEqual(normalize_type_name("[]*User"), ("array", "object", "User"))
        self.assertEqual(normalize_type_name("readonly string[]"), ("array", "string", None))

    def test_singularize_invariants(self) -> None:
        self.assertEqual(singularize("status"), "status")
        self.assertEqual(singularize("analysis"), "analysis")
        self.assertEqual(singularize("news"), "news")
        self.assertEqual(singularize("bus"), "bus")
        self.assertEqual(singularize("categories"), "category")

    def test_strip_comments_preserves_strings_and_lines(self) -> None:
        src = 'const a = "http://x.com"; // fetch("/api/dead")\n/* fetch("/api/dead2") */\nfetch("/api/live");'
        cleaned = strip_comments(src, "c")
        self.assertIn("http://x.com", cleaned)
        self.assertNotIn("/api/dead", cleaned)
        self.assertIn("/api/live", cleaned)
        self.assertEqual(cleaned.count("\n"), src.count("\n"))


class TestExtractorFixes(unittest.TestCase):
    def test_js_ts_nested_braces_type_before_method_comments_rtk_tanstack(self) -> None:
        src = """
        // fetch('/api/commented-out')
        /* axios.get('/api/also-commented') */
        export interface Page<T> {
          id: number;
          meta: { total: number; };
          onClick: () => void;
          nickname: null | string;
        }
        export const UserSchema = z.object({
          id: z.number().int(),
          profile: z.object({ bio: z.string() }),
          email: z.string()
            .optional()
            .nullable(),
        });
        fetch('/api/users', { headers: { Authorization: 'Bearer tok' }, method: 'POST' });
        fetch('/api/items', { type: 'cors', method: 'POST' });
        axios.get<Page<User>>('/api/secret', { headers: { Authorization: 'Bearer x' } });
        axios({ headers: { 'X-API-Key': 'k' }, url: '/api/orders', method: 'PUT' });
        const api = { endpoints: (builder) => ({
          getPosts: builder.query<Post[], void>({ query: () => '/api/posts' }),
          addPost: builder.mutation<Post, Partial<Post>>({ query: (body) => ({ url: '/api/posts', method: 'POST', body }) }),
        })};
        useQuery<User[]>({ queryKey: ['/api/tanstack-users'] });
        """
        eps, models = extract_js_ts(src, "app.ts")
        keys = {(e.method, e.path) for e in eps}
        self.assertNotIn(("GET", "/api/commented-out"), keys)
        self.assertNotIn(("GET", "/api/also-commented"), keys)
        self.assertIn(("POST", "/api/users"), keys)
        self.assertIn(("POST", "/api/items"), keys)
        self.assertIn(("GET", "/api/secret"), keys)
        self.assertIn(("PUT", "/api/orders"), keys)
        self.assertIn(("GET", "/api/posts"), keys)
        self.assertIn(("POST", "/api/posts"), keys)
        self.assertIn(("GET", "/api/tanstack-users"), keys)

        secret_ep = [e for e in eps if e.path == "/api/secret"][0]
        self.assertTrue(secret_ep.requires_auth)
        self.assertIn("Page", models)
        self.assertNotIn("onClick", models["Page"].fields)
        self.assertIn("User", models)
        self.assertTrue(models["User"].fields["email"].optional)
        self.assertTrue(models["User"].fields["email"].nullable)

    def test_htmx_blade_and_form_validation(self) -> None:
        html = """
        <!-- <button hx-get="/api/commented">No</button> -->
        <button data-hx-get="/api/items" hx-headers='{"Authorization": "Bearer x"}'>Load</button>
        <form action=/api/submit method=POST></form>
        <form action="/api/modal" method="dialog"></form>
        """
        eps, _ = extract_htmx(html, "page.blade.php")
        keys = {(e.method, e.path) for e in eps}
        self.assertIn(("GET", "/api/items"), keys)
        self.assertIn(("POST", "/api/submit"), keys)
        self.assertNotIn(("DIALOG", "/api/modal"), keys)
        self.assertNotIn(("GET", "/api/commented"), keys)
        self.assertTrue([e for e in eps if e.path == "/api/items"][0].requires_auth)

        # Verify scanner routes .blade.php properly
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "index.blade.php"
            p.write_text('<div hx-get="/api/blade-items"></div>', encoding="utf-8")
            res = scan_project(tmp)
            self.assertIn(("GET", "/api/blade-items"), {(e.method, e.path) for e in res.endpoints})

    def test_mobile_dart_methods_swift_context_okhttp_java_records(self) -> None:
        dart_src = """
        class Product {
          final int id;
          final String title;
          Product({required this.id, required this.title});
          factory Product.fromJson(Map<String, dynamic> j) {
            return Product(id: j['id'], title: j['title']);
          }
        }
        """
        _, d_models = extract_dart(dart_src, "product.dart")
        self.assertIn("Product", d_models)
        self.assertIn("title", d_models["Product"].fields)

        swift_src = """
        let docs = URL(string: "https://myapp.com/privacy")!
        func load() {
          var req = URLRequest(url: URL(string: "https://api.myapp.com/api/orders")!)
          req.httpMethod = "POST"
        }
        struct Order: Codable {
          let id: Int
          let total: Double
          enum CodingKeys: String, CodingKey { case id, total }
          var formatted: String { return "\\(total)" }
        }
        """
        s_eps, s_models = extract_swift(swift_src, "Orders.swift")
        self.assertEqual([(e.method, e.path) for e in s_eps], [("POST", "/api/orders")])
        self.assertIn("Order", s_models)
        self.assertNotIn("formatted", s_models["Order"].fields)

        java_src = """
        public record Book(int id, String title) {}
        class Repo {
          void call() {
            Request req = new Request.Builder()
              .url("https://api.example.com/api/books")
              .post(body)
              .build();
          }
        }
        """
        j_eps, j_models = extract_kotlin_java(java_src, "BookRepo.java")
        self.assertIn(("POST", "/api/books"), {(e.method, e.path) for e in j_eps})
        self.assertIn("Book", j_models)

        kt_src = "data class TagItem(val id: Int, val tags: List<String> = emptyList())\n"
        _, k_models = extract_kotlin_java(kt_src, "TagItem.kt")
        self.assertIn("TagItem", k_models)
        self.assertIn("tags", k_models["TagItem"].fields)

    def test_backend_csharp_record_python_strict_go_json_dash_rust_serde(self) -> None:
        _, cs_models = extract_csharp("public record UserDto(int Id, string Email);", "UserDto.cs")
        self.assertIn("UserDto", cs_models)
        self.assertIn("email", cs_models["UserDto"].fields)

        py_src = """
        class HelperService:
            timeout: int = 5

        @dataclass
        class RealModel:
            id: int
            tags: list[str]
        """
        _, py_models = extract_python(py_src, "svc.py")
        self.assertNotIn("HelperService", py_models)
        self.assertIn("RealModel", py_models)
        self.assertEqual(py_models["RealModel"].fields["tags"].field_type, "array")

        go_src = """
        type Account struct {
            ID int `json:"id"`
            Password string `json:"-"`
            Email string `json:"email,omitempty"`
        }
        """
        _, go_models = extract_go(go_src, "account.go")
        self.assertIn("Account", go_models)
        self.assertNotIn("password", go_models["Account"].fields)
        self.assertTrue(go_models["Account"].fields["email"].optional)

        rs_src = """
        struct Page<T> {
            #[serde(rename = "totalCount")]
            pub total_count: Option<i64>,
        }
        """
        _, rs_models = extract_rust(rs_src, "page.rs")
        self.assertIn("Page", rs_models)
        self.assertIn("totalCount", rs_models["Page"].fields)
        self.assertEqual(rs_models["Page"].fields["totalCount"].field_type, "integer")

    def test_openapi_yaml_and_31_nullable_and_allof(self) -> None:
        yaml_spec = """
openapi: 3.1.0
info:
  title: Demo
  version: 1.0.0
servers:
  - url: https://api.example.com/v1
paths:
  /pets:
    post:
      requestBody:
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/Pet'
      responses:
        '201':
          description: created
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Pet'
components:
  schemas:
    Pet:
      type: object
      properties:
        id:
          type: integer
        nickname:
          type: [string, null]
"""
        eps, models = extract_openapi_yaml(yaml_spec, "openapi.yaml")
        self.assertEqual([(e.method, e.path, e.request_model) for e in eps], [("POST", "/v1/pets", "Pet")])
        self.assertEqual(models["Pet"].fields["nickname"].field_type, "string")
        self.assertTrue(models["Pet"].fields["nickname"].nullable)

    def test_graphql_nested_shorthand_and_python_inline(self) -> None:
        ops = extract_graphql(
            "query GetUsers { users { id profile { avatar } } }\n{ health { status } }",
            "q.graphql",
        )
        self.assertEqual(len(ops), 2)
        self.assertEqual(ops[0].selection_fields, ["id", "profile"])
        self.assertEqual(ops[1].root_field, "health")

        py_ops = extract_graphql('q = gql("""query ListItems { items { id } }""")', "client.py")
        self.assertEqual(len(py_ops), 1)
        self.assertEqual(py_ops[0].name, "ListItems")


class TestSynthesizerStoreExporterConfigCli(unittest.TestCase):
    def test_synthesizer_token_awareness_and_depth_cap(self) -> None:
        synth = DataSynthesizer(seed=42)
        node_model = ModelSpec(
            name="Node",
            fields={
                "id": FieldSpec(name="id", field_type="integer"),
                "paid": FieldSpec(name="paid", field_type="string"),
                "page": FieldSpec(name="page", field_type="integer"),
                "hotel": FieldSpec(name="hotel", field_type="string"),
                "state": FieldSpec(name="state", field_type="string"),
                "inflation": FieldSpec(name="inflation", field_type="number"),
                "child": FieldSpec(name="child", field_type="object", ref_model="Node"),
                "note": FieldSpec(name="note", field_type="string", nullable=True),
            },
        )
        rec = synth.generate_model(node_model, {"Node": node_model}, record_index=4)
        self.assertNotEqual(rec["paid"], "4")
        self.assertFalse(rec["hotel"].startswith("+1-555-"))
        self.assertIn(rec["state"], {"CA", "TX", "NY", "WA", "MA", "CO", "OR", "IL", "FL", "NC"})
        self.assertIsNone(rec["note"])
        # Depth 2 caps cleanly to {} rather than {"key": ...}
        self.assertEqual(rec["child"]["child"]["child"], {})

    def test_store_numeric_sort_none_last_pagination_multival_dup_id_deep_patch(self) -> None:
        sr = ScanResult(root_dir=".", endpoints=[EndpointSpec(method="GET", path="/api/items", collection="items", is_collection=True)])
        st = StateStore(
            sr,
            initial_count=0,
            default_page_limit=2,
            seed_data={
                "items": [
                    {"id": 1, "price": 100, "status": "active", "meta": {"a": 1, "b": 2}},
                    {"id": 2, "price": None, "status": "pending", "meta": {"a": 3}},
                    {"id": 3, "price": 2, "status": "archived"},
                    {"id": 4, "price": 10, "status": "active"},
                ]
            },
        )
        asc, _ = st.list_items("items", query={"sort": ["price"]})
        self.assertEqual([r["price"] for r in asc], [2, 10, 100, None])

        desc, _ = st.list_items("items", query={"sort": ["-price"]})
        self.assertEqual([r["price"] for r in desc], [100, 10, 2, None])

        # ?page=2 without ?limit= uses default_page_limit=2
        page2, total = st.list_items("items", query={"page": ["2"]})
        self.assertEqual(total, 4)
        self.assertEqual(len(page2), 2)

        # Multi-value filter
        multi, _ = st.list_items("items", query={"status": ["active", "pending"]})
        self.assertEqual(len(multi), 3)

        # Leaf-only search does not match dict syntax
        syntax_hits, _ = st.list_items("items", query={"q": ["{'a'"]})
        self.assertEqual(syntax_hits, [])

        # Duplicate ID rejected
        with self.assertRaises(DuplicateIDError):
            st.create_item("items", {"id": 1, "price": 5})

        # Deep-merge PATCH preserves untouched nested keys
        patched = st.patch_item("items", "1", {"meta": {"b": 99}})
        self.assertEqual(patched["meta"], {"a": 1, "b": 99})

        # Bool id does not skew _compute_next_id
        self.assertEqual(StateStore._compute_next_id([{"id": True}]), 1)

    def test_exporter_openapi_nullable_no_dangling_ref_and_markdown_sections(self) -> None:
        m = ModelSpec(
            name="Item",
            language="typescript",
            fields={
                "id": FieldSpec(name="id", field_type="integer"),
                "bio": FieldSpec(name="bio", field_type="string", nullable=True),
                "ext": FieldSpec(name="ext", field_type="object", ref_model="MissingExternal"),
            },
        )
        sr = ScanResult(
            root_dir="demo",
            endpoints=[EndpointSpec(method="GET", path="/api/items", collection="items", is_collection=True, response_model="Item")],
            models={"Item": m},
        )
        spec = build_openapi_spec(sr)
        self.assertEqual(spec["components"]["schemas"]["Item"]["properties"]["bio"]["type"], ["string", "null"])
        self.assertNotIn("$ref", spec["components"]["schemas"]["Item"]["properties"]["ext"])
        self.assertNotIn("securitySchemes", spec["components"])

        md = export_markdown(sr)
        self.assertIn("## Models", md)
        self.assertIn("### `Item`", md)

        seed_txt = export_seed(sr, seed_data={"items": [{"id": 99, "bio": "custom"}]})
        self.assertEqual(json.loads(seed_txt)["items"][0]["id"], 99)

    def test_config_validation_and_cli_zero_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                load_config(root, root / "missing.json")

            bad = root / "bad.json"
            bad.write_text(json.dumps({"port": None}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(root, bad)

            bad_bool = root / "bad_bool.json"
            bad_bool.write_text(json.dumps({"cors": "false"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(root, bad_bool)

            nested_cfg = write_default_config(root / "sub" / "mirage.json")
            self.assertTrue(nested_cfg.is_file())
            self.assertIn("base_prefix", json.loads(nested_cfg.read_text(encoding="utf-8")))

            # CLI --count 0 must NOT fall back to default 5
            (root / "app.ts").write_text("fetch('/api/items');", encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli_main(["export", str(root), "--format", "seed", "--count", "0"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(buf.getvalue())["items"], [])

            # Missing --state-file returns error code 1
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                code = cli_main(["spin", str(root), "--state-file", str(root / "nope.json")])
            self.assertEqual(code, 1)


class TestServerFixes(unittest.TestCase):
    def test_head_form_urlencoding_duplicate_id_rpc_graphql_get_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.ts").write_text(
                "export interface Item { id: number; name: string; }\n"
                "axios.get<Item[]>('/api/items');\n"
                "axios.post('/api/auth/login');\n"
                "axios.get<Item>('/api/users/42/posts/99');\n",
                encoding="utf-8",
            )
            cfg = MirageConfig(
                host="127.0.0.1",
                port=0,
                seed=1,
                initial_count=2,
                error_rate=0.0,
                max_body_bytes=2048,
                routes=[
                    RouteOverride(
                        method="GET",
                        path="/api/html-partial",
                        status=200,
                        response="<p>Hello HTMX</p>",
                        headers={"Content-Type": "text/html; charset=utf-8"},
                    )
                ],
            )
            scan = scan_project(root)
            with MirageServer(scan, config=cfg, quiet=True) as srv:
                # HEAD sends non-zero Content-Length and empty body
                conn = http.client.HTTPConnection(srv.host, srv.port)
                conn.request("HEAD", "/api/items")
                hresp = conn.getresponse()
                hbody = hresp.read()
                self.assertEqual(hresp.status, 200)
                self.assertEqual(hbody, b"")
                self.assertGreater(int(hresp.getheader("Content-Length", "0")), 0)
                conn.close()

                # Non-JSON override returns raw HTML with single Content-Type
                st, hdrs, body = _req(f"{srv.url}/api/html-partial")
                self.assertEqual(st, 200)
                self.assertEqual(body, "<p>Hello HTMX</p>")
                self.assertIn("text/html", hdrs.get("Content-Type", ""))

                # Form-urlencoded POST works
                st, _, created = _req(
                    f"{srv.url}/api/items",
                    method="POST",
                    body="name=FormItem",
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                self.assertEqual(st, 201)
                self.assertEqual(created["name"], "FormItem")

                # Duplicate ID -> 409 Conflict
                st, _, _ = _req(f"{srv.url}/api/items", method="POST", body={"id": 1, "name": "Dup"})
                self.assertEqual(st, 409)

                # Oversized body -> 413 Payload Too Large
                st, _, _ = _req(f"{srv.url}/api/items", method="POST", body="x" * 3000)
                self.assertEqual(st, 413)

                # RPC action POST /api/auth/login returns 200 with token
                st, _, login_resp = _req(f"{srv.url}/api/auth/login", method="POST", body={"email": "a@b.com"})
                self.assertEqual(st, 200)
                self.assertTrue(login_resp["ok"])
                self.assertIn("token", login_resp)

                # URL-encoded item ID
                st, _, created_enc = _req(f"{srv.url}/api/items", method="POST", body={"id": "a@b.com", "name": "Enc"})
                self.assertEqual(st, 201)
                st, _, fetched_enc = _req(f"{srv.url}/api/items/a%40b.com")
                self.assertEqual(st, 200)
                self.assertEqual(fetched_enc["name"], "Enc")

                # GraphQL GET with inline args + alias
                gql_q = urllib.parse.quote('query { one: item(id: "1") { id name } }')
                st, _, gql_res = _req(f"{srv.url}/graphql?query={gql_q}")
                self.assertEqual(st, 200)
                self.assertEqual(gql_res["data"]["one"]["id"], 1)

                # GraphQL delete without id returns error instead of deleting id 1
                st, _, del_res = _req(
                    f"{srv.url}/graphql",
                    method="POST",
                    body={"query": "mutation { deleteItem { id deleted } }"},
                )
                self.assertEqual(st, 200)
                self.assertIn("errors", del_res)
                st, _, still_there = _req(f"{srv.url}/api/items/1")
                self.assertEqual(st, 200)
                self.assertEqual(still_there["id"], 1)

                # CORS echoes requested headers
                st, chdrs, _ = _req(
                    f"{srv.url}/api/items",
                    method="OPTIONS",
                    headers={"Access-Control-Request-Headers": "X-Custom-Trace, Authorization"},
                )
                self.assertEqual(st, 204)
                self.assertIn("X-Custom-Trace", chdrs.get("Access-Control-Allow-Headers", ""))

    def test_create_server_loads_mirage_json_and_version_is_1_0_0(self) -> None:
        self.assertEqual(mirage.__version__, "1.0.0")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.ts").write_text("fetch('/api/items');", encoding="utf-8")
            write_default_config(root)
            with create_server(root, port=0, quiet=True) as srv:
                st, _, body = _req(f"{srv.url}/api/health")
                self.assertEqual(st, 200)
                self.assertEqual(body["service"], "mirage")


if __name__ == "__main__":
    unittest.main()
