"""End-to-end HTTP and GraphQL integration tests for MirageServer."""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from mirage.models import MirageConfig, RouteOverride
from mirage.scanner import scan_project
from mirage.server import MirageServer


def _http_request(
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
        else:
            data = str(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw) if raw else None
            return resp.status, dict(resp.headers.items()), parsed
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = raw
        return err.code, dict(err.headers.items()), parsed


class TestMirageServer(unittest.TestCase):
    def _build_fixture_repo(self, root: Path) -> None:
        (root / "types.ts").write_text(
            "export interface Task {\n"
            "  id: number;\n"
            "  title: string;\n"
            "  status: 'todo' | 'done';\n"
            "}\n",
            encoding="utf-8",
        )
        (root / "api.ts").write_text(
            "import axios from 'axios';\n"
            "export const listTasks = () => axios.get<Task[]>('/api/tasks');\n"
            "export const getTask = (id: number) => axios.get<Task>(`/api/tasks/${id}`);\n"
            "export const createTask = (t: Partial<Task>) => axios.post<Task>('/api/tasks', t);\n",
            encoding="utf-8",
        )
        (root / "ops.graphql").write_text(
            "query GetTasks { tasks { id title status } }\n"
            "mutation CreateTask($input: TaskInput!) { createTask(input: $input) { id title status } }\n",
            encoding="utf-8",
        )

    def test_full_rest_crud_cors_and_admin_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._build_fixture_repo(root)
            scan = scan_project(root)
            cfg = MirageConfig(
                host="127.0.0.1",
                port=0,
                seed=7,
                initial_count=3,
                routes=[RouteOverride(method="GET", path="/api/custom-health", status=200, response={"ok": True})],
            )
            with MirageServer(scan, config=cfg, quiet=True) as srv:
                # CORS preflight
                status, headers, _ = _http_request(f"{srv.url}/api/tasks", method="OPTIONS")
                self.assertEqual(status, 204)
                self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")

                # Custom override
                status, _, body = _http_request(f"{srv.url}/api/custom-health")
                self.assertEqual(status, 200)
                self.assertEqual(body, {"ok": True})

                # GET list
                status, headers, items = _http_request(f"{srv.url}/api/tasks")
                self.assertEqual(status, 200)
                self.assertEqual(len(items), 3)
                self.assertEqual(headers.get("X-Total-Count"), "3")

                # POST new item
                status, _, created = _http_request(
                    f"{srv.url}/api/tasks",
                    method="POST",
                    body={"title": "Ship mirage v1.0.0", "status": "todo"},
                )
                self.assertEqual(status, 201)
                new_id = created["id"]

                # GET single item
                status, _, fetched = _http_request(f"{srv.url}/api/tasks/{new_id}")
                self.assertEqual(status, 200)
                self.assertEqual(fetched["title"], "Ship mirage v1.0.0")

                # PATCH (via sibling CRUD)
                status, _, patched = _http_request(
                    f"{srv.url}/api/tasks/{new_id}",
                    method="PATCH",
                    body={"status": "done"},
                )
                self.assertEqual(status, 200)
                self.assertEqual(patched["status"], "done")

                # DELETE & verify 404
                status, _, _ = _http_request(f"{srv.url}/api/tasks/{new_id}", method="DELETE")
                self.assertEqual(status, 204)
                status, _, _ = _http_request(f"{srv.url}/api/tasks/{new_id}")
                self.assertEqual(status, 404)

                # Invalid JSON body -> 400
                status, _, _ = _http_request(
                    f"{srv.url}/api/tasks",
                    method="POST",
                    body="{not-json",
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(status, 400)

                # Admin routes + OpenAPI + Reset
                status, _, routes_doc = _http_request(f"{srv.url}/__mirage/routes")
                self.assertEqual(status, 200)
                self.assertGreaterEqual(len(routes_doc["endpoints"]), 3)

                status, _, oa_doc = _http_request(f"{srv.url}/__mirage/openapi.json")
                self.assertEqual(status, 200)
                self.assertEqual(oa_doc["openapi"], "3.1.0")

                status, _, reset_doc = _http_request(f"{srv.url}/__mirage/reset", method="POST")
                self.assertEqual(status, 200)
                self.assertEqual(reset_doc["status"], "reset")

    def test_graphql_queries_and_mutations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._build_fixture_repo(root)
            scan = scan_project(root)
            cfg = MirageConfig(host="127.0.0.1", port=0, seed=7, initial_count=2)
            with MirageServer(scan, config=cfg, quiet=True) as srv:
                status, _, resp = _http_request(
                    f"{srv.url}/graphql",
                    method="POST",
                    body={"query": "query GetTasks { tasks { id title status } }"},
                )
                self.assertEqual(status, 200)
                self.assertEqual(len(resp["data"]["tasks"]), 2)

                status, _, mresp = _http_request(
                    f"{srv.url}/graphql",
                    method="POST",
                    body={
                        "query": "mutation CreateTask($input: TaskInput!) { createTask(input: $input) { id title status } }",
                        "variables": {"input": {"title": "GraphQL Task", "status": "todo"}},
                    },
                )
                self.assertEqual(status, 200)
                self.assertEqual(mresp["data"]["createTask"]["title"], "GraphQL Task")

                status, _, after = _http_request(
                    f"{srv.url}/graphql",
                    method="POST",
                    body={"query": "query GetTasks { tasks { id title } }"},
                )
                self.assertEqual(len(after["data"]["tasks"]), 3)

    def test_auth_and_chaos_error_rate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._build_fixture_repo(root)
            scan = scan_project(root)

            # Auth test
            auth_cfg = MirageConfig(host="127.0.0.1", port=0, require_auth=True, auth_token="secret123")
            with MirageServer(scan, config=auth_cfg, quiet=True) as srv:
                status, _, _ = _http_request(f"{srv.url}/api/tasks")
                self.assertEqual(status, 401)
                status, _, _ = _http_request(
                    f"{srv.url}/api/tasks",
                    headers={"Authorization": "Bearer secret123"},
                )
                self.assertEqual(status, 200)

            # Chaos 100% error rate test
            chaos_cfg = MirageConfig(host="127.0.0.1", port=0, error_rate=1.0)
            with MirageServer(scan, config=chaos_cfg, quiet=True) as srv:
                status, _, body = _http_request(f"{srv.url}/api/tasks")
                self.assertEqual(status, 503)
                self.assertTrue(body["mirage"])


if __name__ == "__main__":
    unittest.main()
