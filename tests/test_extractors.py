"""Unit tests for Mirage multi-ecosystem extractors and URL normalization."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mirage.extractors.common import infer_collection_name, normalize_url_to_path
from mirage.scanner import scan_project


class TestUrlNormalization(unittest.TestCase):
    def test_strips_base_url_and_normalizes_params(self) -> None:
        path, params, query = normalize_url_to_path("${API_URL}/api/v1/users/${user.id}?role=admin&page=2")
        self.assertEqual(path, "/api/v1/users/:id")
        self.assertEqual(params, ["id"])
        self.assertIn("role", query)
        self.assertIn("page", query)

    def test_skips_static_assets_and_mailto(self) -> None:
        self.assertEqual(normalize_url_to_path("/assets/logo.png"), (None, [], []))
        self.assertEqual(normalize_url_to_path("mailto:test@example.com"), (None, [], []))
        self.assertEqual(normalize_url_to_path("#section-1"), (None, [], []))

    def test_infers_collection_and_item(self) -> None:
        self.assertEqual(infer_collection_name("/api/v2/orders"), ("orders", False))
        self.assertEqual(infer_collection_name("/api/v2/orders/:orderId"), ("orders", True))
        self.assertEqual(infer_collection_name("/api/users/:userId/invoices"), ("invoices", False))


class TestMultiEcosystemExtractors(unittest.TestCase):
    def test_js_ts_and_zod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "models.ts").write_text(
                "export interface User {\n"
                "  id: number;\n"
                "  email: string;\n"
                "  role: 'admin' | 'member';\n"
                "  active: boolean;\n"
                "}\n"
                "export const OrderSchema = z.object({\n"
                "  id: z.number().int(),\n"
                "  total: z.number(),\n"
                "  status: z.enum(['pending', 'paid']),\n"
                "});\n",
                encoding="utf-8",
            )
            (root / "client.tsx").write_text(
                "import axios from 'axios';\n"
                "export const getUsers = () => axios.get<User[]>('/api/users?role=admin');\n"
                "export const createUser = (u: User) => fetch('/api/users', { method: 'POST', headers: { Authorization: 'Bearer x' } });\n"
                "export const getOrder = (id: string) => useSWR<Order>(`/api/orders/${id}`);\n",
                encoding="utf-8",
            )
            res = scan_project(root)
            self.assertIn("User", res.models)
            self.assertIn("Order", res.models)
            self.assertEqual(res.models["User"].fields["role"].enum_values, ["admin", "member"])
            keys = {(ep.method, ep.path) for ep in res.endpoints}
            self.assertIn(("GET", "/api/users"), keys)
            self.assertIn(("POST", "/api/users"), keys)
            self.assertIn(("GET", "/api/orders/:id"), keys)
            post_ep = [ep for ep in res.endpoints if ep.key == ("POST", "/api/users")][0]
            self.assertTrue(post_ep.requires_auth)
            self.assertEqual(post_ep.response_model, "User")

    def test_htmx_and_html_forms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "index.html").write_text(
                '<button hx-get="/api/tasks" hx-target="#list">Load</button>\n'
                '<button hx-delete="/api/tasks/42">Delete</button>\n'
                '<form action="/api/tasks" method="POST"><input name="title"/></form>\n',
                encoding="utf-8",
            )
            res = scan_project(root)
            keys = {(ep.method, ep.path) for ep in res.endpoints}
            self.assertIn(("GET", "/api/tasks"), keys)
            self.assertIn(("DELETE", "/api/tasks/:id"), keys)
            self.assertIn(("POST", "/api/tasks"), keys)

    def test_mobile_dart_swift_kotlin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "api.dart").write_text(
                "class Ticket {\n  final int id;\n  final String subject;\n}\n"
                "Future<void> load() async { await dio.get<List<Ticket>>('/api/tickets'); }\n",
                encoding="utf-8",
            )
            (root / "service.swift").write_text(
                "struct Invoice: Codable {\n  let id: Int\n  let amount: Double\n}\n"
                'AF.request("https://api.example.com/api/invoices", method: .get)\n',
                encoding="utf-8",
            )
            (root / "Api.kt").write_text(
                "data class Note(val id: Int, val body: String)\n"
                '@GET("/api/notes/{noteId}")\n'
                "suspend fun getNote(noteId: Int): Note\n",
                encoding="utf-8",
            )
            res = scan_project(root)
            self.assertIn("Ticket", res.models)
            self.assertIn("Invoice", res.models)
            self.assertIn("Note", res.models)
            keys = {(ep.method, ep.path) for ep in res.endpoints}
            self.assertIn(("GET", "/api/tickets"), keys)
            self.assertIn(("GET", "/api/invoices"), keys)
            self.assertIn(("GET", "/api/notes/:noteId"), keys)

    def test_backend_clients_csharp_python_go_rust(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Client.cs").write_text(
                "public class Book { public int Id { get; set; } public string Title { get; set; } }\n"
                'var books = await _httpClient.GetFromJsonAsync<List<Book>>("/api/books");\n',
                encoding="utf-8",
            )
            (root / "client.py").write_text(
                "class Customer(BaseModel):\n    id: int\n    email: str\n\n"
                'resp = httpx.post("http://localhost:8080/api/customers", json={})\n',
                encoding="utf-8",
            )
            (root / "client.go").write_text(
                'type Metric struct {\n  ID int `json:"id"`\n  Value float64 `json:"value"`\n}\n'
                'http.Get("http://localhost:8080/api/metrics")\n',
                encoding="utf-8",
            )
            (root / "client.rs").write_text(
                "struct Alert {\n  pub id: i64,\n  pub message: String,\n}\n"
                'client.delete("http://localhost:8080/api/alerts/{id}");\n',
                encoding="utf-8",
            )
            res = scan_project(root)
            for m in ("Book", "Customer", "Metric", "Alert"):
                self.assertIn(m, res.models)
            keys = {(ep.method, ep.path) for ep in res.endpoints}
            self.assertIn(("GET", "/api/books"), keys)
            self.assertIn(("POST", "/api/customers"), keys)
            self.assertIn(("GET", "/api/metrics"), keys)
            self.assertIn(("DELETE", "/api/alerts/:id"), keys)

    def test_graphql_and_openapi_and_ignores_node_modules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "queries.graphql").write_text(
                "query ListProjects { projects { id name status } }\n"
                "mutation CreateProject($input: ProjectInput!) { createProject(input: $input) { id name } }\n",
                encoding="utf-8",
            )
            spec = {
                "openapi": "3.0.3",
                "info": {"title": "Sample", "version": "1.0.0"},
                "paths": {
                    "/api/widgets": {
                        "get": {
                            "responses": {
                                "200": {
                                    "description": "ok",
                                    "content": {
                                        "application/json": {
                                            "schema": {"type": "array", "items": {"$ref": "#/components/schemas/Widget"}}
                                        }
                                    },
                                }
                            }
                        }
                    }
                },
                "components": {
                    "schemas": {
                        "Widget": {
                            "type": "object",
                            "properties": {"id": {"type": "integer"}, "label": {"type": "string"}},
                        }
                    }
                },
            }
            (root / "openapi.json").write_text(json.dumps(spec), encoding="utf-8")
            nm = root / "node_modules" / "pkg"
            nm.mkdir(parents=True)
            (nm / "ignored.js").write_text("fetch('/api/should-not-appear');", encoding="utf-8")

            res = scan_project(root)
            self.assertEqual(len(res.graphql_ops), 2)
            keys = {(ep.method, ep.path) for ep in res.endpoints}
            self.assertIn(("GET", "/api/widgets"), keys)
            self.assertNotIn(("GET", "/api/should-not-appear"), keys)
            self.assertIn("Widget", res.models)


if __name__ == "__main__":
    unittest.main()
