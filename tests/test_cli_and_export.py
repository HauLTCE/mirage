"""CLI, config, and export tests for Mirage."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from mirage.cli import main as cli_main
from mirage.config import load_config


class TestCliAndExport(unittest.TestCase):
    def _run_cli(self, argv: list[str]) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli_main(argv)
        return code, buf.getvalue()

    def test_scan_export_init_ecosystems_demo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.ts").write_text(
                "export interface Item { id: number; name: string; price: number; }\n"
                "export const getItems = () => fetch('/api/items');\n"
                "export const getItem = (id: number) => fetch(`/api/items/${id}`);\n",
                encoding="utf-8",
            )

            # scan --json
            code, out = self._run_cli(["scan", str(root), "--json"])
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(data["endpoint_count"], 2)
            self.assertIn("Item", data["models"])

            # export openapi
            oa_path = root / "openapi.json"
            code, _ = self._run_cli(["export", str(root), "--format", "openapi", "--out", str(oa_path)])
            self.assertEqual(code, 0)
            spec = json.loads(oa_path.read_text(encoding="utf-8"))
            self.assertEqual(spec["openapi"], "3.1.0")
            self.assertIn("/api/items", spec["paths"])
            self.assertIn("/api/items/{id}", spec["paths"])
            self.assertIn("Item", spec["components"]["schemas"])

            # export seed
            code, seed_out = self._run_cli(["export", str(root), "--format", "seed", "--count", "2"])
            self.assertEqual(code, 0)
            seed_json = json.loads(seed_out)
            self.assertEqual(len(seed_json["items"]), 2)

            # export markdown
            code, md_out = self._run_cli(["export", str(root), "--format", "markdown"])
            self.assertEqual(code, 0)
            self.assertIn("| `GET` | `/api/items` |", md_out)

            # init mirage.json
            code, _ = self._run_cli(["init", str(root)])
            self.assertEqual(code, 0)
            cfg = load_config(root)
            self.assertEqual(cfg.port, 8080)
            self.assertEqual(len(cfg.routes), 1)

            # ecosystems --json
            code, eco_out = self._run_cli(["ecosystems", "--json"])
            self.assertEqual(code, 0)
            ecos = json.loads(eco_out)
            self.assertGreaterEqual(len(ecos), 12)

            # demo --json
            code, demo_out = self._run_cli(["demo", "--json"])
            self.assertEqual(code, 0)
            demo = json.loads(demo_out)
            self.assertEqual(demo["initial_count"], 3)
            self.assertEqual(demo["count_after_post"], 4)


if __name__ == "__main__":
    unittest.main()
