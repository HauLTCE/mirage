"""Thread-safe in-memory stateful CRUD store for Mirage."""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any

from .models import ScanResult
from .synthesizer import DataSynthesizer


def _iter_leaf_strings(value: Any) -> list[str]:
    """Extract lowercase string representations of leaf scalar values (skipping dict/list syntax)."""
    if value is None:
        return []
    if isinstance(value, dict):
        out: list[str] = []
        for v in value.values():
            out.extend(_iter_leaf_strings(v))
        return out
    if isinstance(value, list):
        out = []
        for v in value:
            out.extend(_iter_leaf_strings(v))
        return out
    return [str(value).lower()]


def _deep_merge(target: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge nested dictionaries for PATCH operations."""
    result = copy.deepcopy(target)
    for k, v in patch.items():
        if k == "id":
            continue
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v)
    return result


def _sort_key_for_value(val: Any) -> tuple[int, Any]:
    """Type-aware sort key: numbers sort numerically, booleans as bools, strings case-insensitively."""
    if isinstance(val, bool):
        return (0, int(val))
    if isinstance(val, (int, float)):
        return (1, float(val))
    if isinstance(val, str):
        return (2, val.lower())
    return (3, str(val).lower())


def _parse_optional_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    try:
        return int(s)
    except ValueError:
        return None


class DuplicateIDError(ValueError):
    """Raised when attempting to create a record with an ID that already exists."""


class StateStore:
    """Manages stateful collections of JSON records with CRUD, filtering, sorting, and pagination."""

    def __init__(
        self,
        scan_result: ScanResult,
        seed: int = 42,
        initial_count: int = 5,
        seed_data: dict[str, list[dict[str, Any]]] | None = None,
        default_page_limit: int = 20,
    ) -> None:
        self._lock = threading.RLock()
        self.scan_result = scan_result
        self.seed = seed
        self.initial_count = max(0, initial_count)
        self.default_page_limit = max(1, default_page_limit)
        self._custom_seed_data = copy.deepcopy(seed_data or {})
        self._synth = DataSynthesizer(seed=seed)
        self._collections: dict[str, list[dict[str, Any]]] = {}
        self._next_ids: dict[str, int] = {}
        self._initialize()

    def _initialize(self) -> None:
        with self._lock:
            self._synth.reset()
            self._collections = {}
            self._next_ids = {}

            col_models: dict[str, str | None] = {}
            for ep in self.scan_result.endpoints:
                col = ep.collection or "items"
                if col not in col_models or (ep.response_model and not col_models[col]):
                    col_models[col] = ep.response_model

            for op in self.scan_result.graphql_ops:
                col = op.root_field.lower()
                if col not in col_models:
                    col_models[col] = None

            for col in self._custom_seed_data:
                if col not in col_models:
                    col_models[col] = None

            for col, model_name in sorted(col_models.items()):
                if col in self._custom_seed_data:
                    rows = copy.deepcopy(self._custom_seed_data[col])
                else:
                    rows = []
                    model = self.scan_result.models.get(model_name) if model_name else None
                    for idx in range(1, self.initial_count + 1):
                        if model:
                            rows.append(self._synth.generate_model(model, self.scan_result.models, record_index=idx))
                        else:
                            rows.append(self._synth.generate_generic_record(col, record_index=idx))
                self._collections[col] = rows
                self._next_ids[col] = self._compute_next_id(rows)

    @staticmethod
    def _compute_next_id(rows: list[dict[str, Any]]) -> int:
        max_id = 0
        for r in rows:
            val = r.get("id")
            if isinstance(val, int) and not isinstance(val, bool):
                max_id = max(max_id, val)
            elif isinstance(val, str) and val.isdigit():
                max_id = max(max_id, int(val))
        return max_id + 1

    def collection_names(self) -> list[str]:
        """Return active collection names without deep-copying all records."""
        with self._lock:
            return list(self._collections.keys())

    def reset(self) -> None:
        """Reset all collections back to their initial deterministic state."""
        self._initialize()

    def ensure_collection(self, collection: str, model_name: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if collection not in self._collections:
                rows: list[dict[str, Any]] = []
                model = self.scan_result.models.get(model_name) if model_name else None
                for idx in range(1, self.initial_count + 1):
                    if model:
                        rows.append(self._synth.generate_model(model, self.scan_result.models, record_index=idx))
                    else:
                        rows.append(self._synth.generate_generic_record(collection, record_index=idx))
                self._collections[collection] = rows
                self._next_ids[collection] = self._compute_next_id(rows)
            return self._collections[collection]

    def list_items(
        self,
        collection: str,
        query: dict[str, list[str]] | None = None,
        model_name: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return (filtered_and_paginated_items, total_matching_count)."""
        with self._lock:
            items = list(self.ensure_collection(collection, model_name=model_name))
            q = query or {}

            # Full-text search (?q=... or ?search=...) across leaf scalar values only
            search_term = (q.get("q") or q.get("search") or [None])[0]
            if search_term:
                needle = search_term.lower()
                items = [
                    row for row in items
                    if any(needle in leaf for leaf in _iter_leaf_strings(row))
                ]

            # Exact field filters (supports multi-value OR: ?status=active&status=pending)
            reserved = {"page", "limit", "per_page", "pageSize", "offset", "sort", "sortBy", "order", "q", "search"}
            for key, vals in q.items():
                if key in reserved or not vals:
                    continue
                targets = {v.lower() for v in vals}
                items = [
                    row for row in items
                    if key in row and str(row[key]).lower() in targets
                ]

            # Type-aware sorting with None/missing values ALWAYS sorted last
            sort_field = (q.get("sort") or q.get("sortBy") or [None])[0]
            if sort_field:
                reverse = False
                if sort_field.startswith("-"):
                    reverse = True
                    sort_field = sort_field[1:]
                order_param = (q.get("order") or [""])[0].lower()
                if order_param == "desc":
                    reverse = True
                elif order_param == "asc":
                    reverse = False
                present = [r for r in items if r.get(sort_field) is not None]
                missing = [r for r in items if r.get(sort_field) is None]
                present.sort(key=lambda r: _sort_key_for_value(r.get(sort_field)), reverse=reverse)
                items = present + missing

            total = len(items)

            # Pagination (?page=1&limit=10, ?page=2, or ?offset=0&limit=10)
            limit_val = _parse_optional_int((q.get("limit") or q.get("per_page") or q.get("pageSize") or [None])[0])
            page_val = _parse_optional_int((q.get("page") or [None])[0])
            offset_val = _parse_optional_int((q.get("offset") or [None])[0])

            if limit_val is not None or page_val is not None or offset_val is not None:
                limit = max(1, limit_val) if limit_val is not None else self.default_page_limit
                if offset_val is not None:
                    start = max(0, offset_val)
                elif page_val is not None:
                    start = (max(1, page_val) - 1) * limit
                else:
                    start = 0
                items = items[start : start + limit]

            return copy.deepcopy(items), total

    def get_item(self, collection: str, item_id: str, model_name: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            rows = self.ensure_collection(collection, model_name=model_name)
            for row in rows:
                if str(row.get("id")) == str(item_id):
                    return copy.deepcopy(row)
            return None

    def create_item(self, collection: str, payload: dict[str, Any], model_name: str | None = None) -> dict[str, Any]:
        with self._lock:
            rows = self.ensure_collection(collection, model_name=model_name)
            incoming = copy.deepcopy(payload) if isinstance(payload, dict) else {}

            # Reject duplicate explicit IDs
            if "id" in incoming and incoming["id"] not in (None, ""):
                incoming_id = str(incoming["id"])
                if any(str(r.get("id")) == incoming_id for r in rows):
                    raise DuplicateIDError(f"{collection} item with id '{incoming_id}' already exists")

            new_id = self._next_ids.get(collection, len(rows) + 1)

            # Backfill missing non-optional fields from ModelSpec when available
            model = self.scan_result.models.get(model_name) if model_name else None
            if model:
                base_record = self._synth.generate_model(model, self.scan_result.models, record_index=new_id)
                for fname, fspec in model.fields.items():
                    if fspec.optional and fname not in incoming:
                        base_record.pop(fname, None)
                base_record.update(incoming)
                record = base_record
            else:
                record = incoming

            if "id" not in incoming or incoming["id"] in (None, ""):
                if rows and isinstance(rows[0].get("id"), str):
                    record["id"] = str(new_id)
                else:
                    record["id"] = new_id
                self._next_ids[collection] = new_id + 1
            else:
                record["id"] = incoming["id"]
                self._next_ids[collection] = max(
                    self._next_ids.get(collection, 1),
                    self._compute_next_id([record]),
                )

            rows.append(record)
            return copy.deepcopy(record)

    def replace_item(
        self,
        collection: str,
        item_id: str,
        payload: dict[str, Any],
        model_name: str | None = None,
        *,
        upsert: bool = False,
    ) -> dict[str, Any] | None:
        with self._lock:
            rows = self.ensure_collection(collection, model_name=model_name)
            for idx, row in enumerate(rows):
                if str(row.get("id")) == str(item_id):
                    updated = copy.deepcopy(payload) if isinstance(payload, dict) else {}
                    updated["id"] = row.get("id")
                    rows[idx] = updated
                    return copy.deepcopy(updated)
            if upsert:
                new_rec = copy.deepcopy(payload) if isinstance(payload, dict) else {}
                new_rec["id"] = int(item_id) if item_id.isdigit() and (not rows or isinstance(rows[0].get("id"), int)) else item_id
                rows.append(new_rec)
                self._next_ids[collection] = max(
                    self._next_ids.get(collection, 1),
                    self._compute_next_id([new_rec]),
                )
                return copy.deepcopy(new_rec)
            return None

    def patch_item(
        self,
        collection: str,
        item_id: str,
        payload: dict[str, Any],
        model_name: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            rows = self.ensure_collection(collection, model_name=model_name)
            for idx, row in enumerate(rows):
                if str(row.get("id")) == str(item_id):
                    merged = _deep_merge(row, payload) if isinstance(payload, dict) else copy.deepcopy(row)
                    rows[idx] = merged
                    return copy.deepcopy(merged)
            return None

    def delete_item(self, collection: str, item_id: str, model_name: str | None = None) -> bool:
        with self._lock:
            rows = self.ensure_collection(collection, model_name=model_name)
            for idx, row in enumerate(rows):
                if str(row.get("id")) == str(item_id):
                    del rows[idx]
                    return True
            return False

    def snapshot(self) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            return copy.deepcopy(self._collections)

    def save_snapshot(self, path: str | Path) -> Path:
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(self.snapshot(), indent=2) + "\n", encoding="utf-8")
        return dest

    def load_snapshot(self, path: str | Path) -> None:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Snapshot file must contain a JSON object mapping collection names to lists")
        with self._lock:
            self._collections = {
                str(k): [r for r in v if isinstance(r, dict)]
                for k, v in data.items()
                if isinstance(v, list)
            }
            self._next_ids = {k: self._compute_next_id(v) for k, v in self._collections.items()}
