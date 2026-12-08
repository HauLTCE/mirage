"""Expanded CLI contract, determinism, export, and edge-case tests for mirage."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import tomllib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "mirage", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


class TestMirageCliAndPackaging(unittest.TestCase):
    def test_pyproject_zero_dependencies(self) -> None:
        py = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(py["project"].get("dependencies", []), [])

    def test_version_flag_matches_pyproject(self) -> None:
        expected = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        proc = _run_cli("--version")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(expected, proc.stdout + proc.stderr)

    def test_help_and_subcommand_help(self) -> None:
        proc = _run_cli("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for subcmd in ("scan", "spin", "export", "init", "ecosystems", "demo"):
            self.assertIn(subcmd, proc.stdout)
            sub_help = _run_cli(subcmd, "--help")
            self.assertEqual(sub_help.returncode, 0, sub_help.stderr)

    def test_ecosystems_json_valid(self) -> None:
        proc = _run_cli("ecosystems", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIsInstance(data, (list, dict))
        self.assertTrue(len(data) > 0)

    def test_demo_json_valid(self) -> None:
        proc = _run_cli("demo", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIsInstance(data, dict)

    def test_scan_empty_directory_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = _run_cli("scan", tmp, "--json")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertIsInstance(payload, dict)

    def test_export_openapi_seed_and_markdown_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp) / "client.ts"
            src.write_text(
                'export interface Item { id: number; name: string; price: number; }\n'
                'export const listItems = () => fetch("/api/items");\n',
                encoding="utf-8",
            )
            oa = _run_cli("export", tmp, "--format", "openapi")
            self.assertEqual(oa.returncode, 0, oa.stderr)
            oa_json = json.loads(oa.stdout)
            self.assertIn("openapi", oa_json)

            seed1 = _run_cli("export", tmp, "--format", "seed", "--seed", "77", "--count", "3")
            seed2 = _run_cli("export", tmp, "--format", "seed", "--seed", "77", "--count", "3")
            self.assertEqual(seed1.returncode, 0, seed1.stderr)
            self.assertEqual(seed1.stdout, seed2.stdout)

            md = _run_cli("export", tmp, "--format", "markdown")
            self.assertEqual(md.returncode, 0, md.stderr)
            self.assertIn("/api/items", md.stdout)

    def test_init_creates_mirage_json_and_respects_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc1 = _run_cli("init", tmp)
            self.assertEqual(proc1.returncode, 0, proc1.stderr)
            cfg = pathlib.Path(tmp) / "mirage.json"
            self.assertTrue(cfg.is_file())
            json.loads(cfg.read_text(encoding="utf-8"))
            # Without --force, second init should not succeed silently
            proc2 = _run_cli("init", tmp)
            self.assertNotEqual(proc2.returncode, 0)
            proc3 = _run_cli("init", tmp, "--force")
            self.assertEqual(proc3.returncode, 0, proc3.stderr)

    def test_unknown_command_exits_nonzero(self) -> None:
        proc = _run_cli("nonexistent-command")
        self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
