"""Unit tests for DataSynthesizer and StateStore."""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from mirage.models import EndpointSpec, FieldSpec, ModelSpec, ScanResult
from mirage.store import StateStore
from mirage.synthesizer import DataSynthesizer


class TestSynthesizerAndStore(unittest.TestCase):
    def _sample_scan(self) -> ScanResult:
        user_model = ModelSpec(
            name="User",
            fields={
                "id": FieldSpec(name="id", field_type="integer"),
                "email": FieldSpec(name="email", field_type="string"),
                "name": FieldSpec(name="name", field_type="string"),
                "price": FieldSpec(name="price", field_type="number"),
                "status": FieldSpec(name="status", field_type="string", enum_values=["active", "paused"]),
                "isActive": FieldSpec(name="isActive", field_type="boolean"),
            },
            language="typescript",
        )
        return ScanResult(
            root_dir=".",
            endpoints=[
                EndpointSpec(method="GET", path="/api/users", collection="users", is_collection=True, response_model="User"),
            ],
            models={"User": user_model},
        )

    def test_deterministic_seeding_and_semantic_values(self) -> None:
        scan = self._sample_scan()
        s1 = DataSynthesizer(seed=123)
        s2 = DataSynthesizer(seed=123)
        r1 = s1.generate_model(scan.models["User"], scan.models, record_index=1)
        r2 = s2.generate_model(scan.models["User"], scan.models, record_index=1)
        self.assertEqual(r1, r2)
        self.assertIn("@", r1["email"])
        self.assertIn(r1["status"], ["active", "paused"])
        self.assertIsInstance(r1["price"], float)
        self.assertTrue(r1["isActive"])

    def test_crud_filter_sort_paginate_and_snapshot(self) -> None:
        scan = self._sample_scan()
        store = StateStore(scan, seed=42, initial_count=6)

        items, total = store.list_items("users")
        self.assertEqual(total, 6)
        self.assertEqual(len(items), 6)

        # Pagination
        page2, total_p = store.list_items("users", query={"page": ["2"], "limit": ["2"]})
        self.assertEqual(total_p, 6)
        self.assertEqual(len(page2), 2)
        self.assertEqual(page2[0]["id"], 3)

        # Create, get, patch, replace, delete
        created = store.create_item("users", {"name": "An Tran", "email": "an@example.com", "status": "active"})
        self.assertEqual(created["id"], 7)
        fetched = store.get_item("users", "7")
        self.assertEqual(fetched["name"], "An Tran")

        patched = store.patch_item("users", "7", {"status": "paused"})
        self.assertEqual(patched["status"], "paused")
        self.assertEqual(patched["name"], "An Tran")

        # Filter & search
        filtered, ftotal = store.list_items("users", query={"q": ["An Tran"]})
        self.assertEqual(ftotal, 1)
        self.assertEqual(filtered[0]["id"], 7)

        # Save & reload snapshot
        with tempfile.TemporaryDirectory() as tmp:
            snap_file = Path(tmp) / "state.json"
            store.save_snapshot(snap_file)
            self.assertTrue(store.delete_item("users", "7"))
            self.assertIsNone(store.get_item("users", "7"))
            store.load_snapshot(snap_file)
            self.assertIsNotNone(store.get_item("users", "7"))

        store.reset()
        self.assertIsNone(store.get_item("users", "7"))

    def test_concurrent_creates_are_thread_safe(self) -> None:
        scan = self._sample_scan()
        store = StateStore(scan, seed=1, initial_count=0)
        errors: list[Exception] = []

        def worker(i: int) -> None:
            try:
                store.create_item("users", {"name": f"User {i}"})
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(25)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        items, total = store.list_items("users")
        self.assertEqual(total, 25)
        self.assertEqual(len({item["id"] for item in items}), 25)


if __name__ == "__main__":
    unittest.main()
