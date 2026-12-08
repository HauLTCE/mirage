"""Deterministic, token-aware mock data synthesizer."""

from __future__ import annotations

import datetime
import random
import re
from typing import Any

from .models import FieldSpec, ModelSpec

_FIRST_NAMES = [
    "Linh", "Marcus", "Hannah", "Kenji", "Sofia", "David", "Priya", "Lucas",
    "Nadia", "Owen", "Mei", "Carlos", "Elena", "Samir", "Tessa", "Noah",
]
_LAST_NAMES = [
    "Nguyen", "Patel", "Chen", "Silva", "Kowalski", "Okafor", "Rossi", "Kim",
    "Bennett", "Alvarez", "Sato", "Haddad", "Larsen", "Brooks", "Tran", "Vargas",
]
_COMPANIES = [
    "Northstar Labs", "Redwood Systems", "Harborline Co", "Kestrel Works",
    "Clearwater Tech", "Lumen Studio", "Bramble Logistics", "Silverline Health",
]
_CITIES = [
    "Ho Chi Minh City", "Austin", "Tokyo", "Berlin", "Toronto", "Melbourne",
    "Singapore", "Lisbon", "Seattle", "Seoul",
]
_STATES = ["CA", "TX", "NY", "WA", "MA", "CO", "OR", "IL", "FL", "NC"]
_COUNTRIES = [
    "Vietnam", "United States", "Japan", "Germany", "Canada", "Australia",
    "Singapore", "Portugal", "South Korea", "United Kingdom",
]
_STATUSES = ["active", "pending", "completed", "archived"]
_ORDER_STATUSES = ["pending", "paid", "processing", "shipped", "delivered"]
_ROLES = ["member", "admin", "editor", "viewer"]
_DOMAINS = ["example.com", "northstar.dev", "harborline.io", "kestrel.app"]
_ADJECTIVES = ["Compact", "Modular", "Wireless", "Portable", "Classic", "Precision", "Everyday", "Studio"]
_NOUNS = ["Desk Lamp", "Keyboard", "Notebook", "Backpack", "Headphones", "Coffee Grinder", "Monitor Stand", "USB Hub"]
_TAGS = ["featured", "new", "popular", "beta", "verified", "priority", "sale", "core"]

_CAMEL_SPLIT_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\b)|[A-Z]?[a-z]+|\d+")


def _field_tokens(name: str) -> list[str]:
    """Split camelCase / PascalCase / snake_case / kebab-case into lowercase word tokens."""
    tokens: list[str] = []
    for part in re.split(r"[_-]+", name):
        if not part:
            continue
        found = _CAMEL_SPLIT_RE.findall(part)
        if found:
            tokens.extend(t.lower() for t in found)
        else:
            tokens.append(part.lower())
    return tokens


class DataSynthesizer:
    """Generates realistic, deterministic values from ModelSpec / FieldSpec."""

    def __init__(self, seed: int = 42) -> None:
        self.seed = seed
        self._rng = random.Random(seed)  # noqa: S311 - deterministic mock data

    def reset(self) -> None:
        self._rng = random.Random(self.seed)  # noqa: S311 - deterministic mock data

    def generate_uuid(self) -> str:
        bits = self._rng.getrandbits(128)
        h = f"{bits:032x}"
        return f"{h[0:8]}-{h[8:12]}-4{h[13:16]}-a{h[17:20]}-{h[20:32]}"

    def generate_field_value(
        self,
        field: FieldSpec,
        models: dict[str, ModelSpec],
        depth: int = 0,
        record_index: int = 1,
    ) -> Any:
        if field.example is not None:
            return field.example

        fname = field.name.lower()
        tokens = _field_tokens(field.name)
        token_set = set(tokens)
        is_id_field = fname in {"id", "_id"} or (len(tokens) >= 2 and tokens[-1] == "id")

        # Deterministically emit None for nullable non-ID fields on every 4th record (>1)
        if field.nullable and not is_id_field and record_index > 1 and record_index % 4 == 0:
            return None

        if field.enum_values:
            return self._rng.choice(field.enum_values)

        ftype = field.field_type.lower()

        if ftype == "null":
            return None

        if ftype == "array":
            count = self._rng.randint(2, 3)
            if field.ref_model and field.ref_model in models:
                if depth >= 2:
                    return []
                return [
                    self.generate_model(models[field.ref_model], models, depth=depth + 1, record_index=i + 1)
                    for i in range(count)
                ]
            if token_set & {"tag", "tags", "label", "labels", "category", "categories"}:
                return self._rng.sample(_TAGS, k=min(count, len(_TAGS)))
            elem_type = field.items_type or "string"
            elem_spec = FieldSpec(name=fname.rstrip("s") or "item", field_type=elem_type)
            return [
                self.generate_field_value(elem_spec, models, depth=depth + 1, record_index=i + 1)
                for i in range(count)
            ]

        if ftype == "object":
            if field.ref_model and field.ref_model in models:
                if depth >= 2:
                    return {}
                return self.generate_model(models[field.ref_model], models, depth=depth + 1, record_index=record_index)
            return {"key": f"value_{record_index}", "active": True}

        if ftype == "boolean":
            if token_set & {"deleted", "disabled", "banned", "archived", "locked", "hidden"}:
                return False
            if token_set & {"active", "enabled", "verified", "published", "stock", "available"}:
                return True
            return bool(self._rng.randint(0, 1))

        if ftype == "integer" or (ftype == "number" and is_id_field):
            if is_id_field:
                return record_index
            if "age" in token_set:
                return self._rng.randint(21, 64)
            if token_set & {"count", "qty", "quantity", "stock", "items", "total"}:
                return self._rng.randint(1, 50)
            if "port" in token_set:
                return self._rng.choice([3000, 5000, 8000, 8080])
            if "year" in token_set:
                return self._rng.randint(2020, 2026)
            if token_set & {"rating", "score", "stars"}:
                return self._rng.randint(1, 5)
            return self._rng.randint(10, 500)

        if ftype == "number":
            if token_set & {"price", "amount", "total", "cost", "subtotal", "balance", "fee", "salary", "budget"}:
                return round(self._rng.uniform(9.5, 499.99), 2)
            if token_set & {"rate", "ratio", "tax", "discount", "percent", "percentage"}:
                return round(self._rng.uniform(0.05, 0.25), 2)
            if token_set & {"lat", "latitude"}:
                return round(self._rng.uniform(-45.0, 55.0), 6)
            if token_set & {"lng", "lon", "longitude"}:
                return round(self._rng.uniform(-120.0, 140.0), 6)
            if "rating" in token_set:
                return round(self._rng.uniform(3.5, 5.0), 1)
            return round(self._rng.uniform(1.0, 250.0), 2)

        return self._generate_semantic_string(field.name, tokens, token_set, is_id_field, record_index)

    def _generate_semantic_string(
        self,
        raw_name: str,
        tokens: list[str],
        token_set: set[str],
        is_id_field: bool,
        record_index: int,
    ) -> str:
        fname = raw_name.lower()
        first = _FIRST_NAMES[(record_index - 1 + self._rng.randint(0, 3)) % len(_FIRST_NAMES)]
        last = _LAST_NAMES[(record_index - 1 + self._rng.randint(0, 3)) % len(_LAST_NAMES)]

        if token_set & {"uuid", "guid"}:
            return self.generate_uuid()
        if is_id_field:
            return str(record_index)
        if "email" in token_set:
            domain = self._rng.choice(_DOMAINS)
            return f"{first.lower()}.{last.lower()}{record_index}@{domain}"
        if fname in {"firstname", "first_name", "givenname", "given_name"}:
            return first
        if fname in {"lastname", "last_name", "familyname", "family_name", "surname"}:
            return last
        if token_set & {"username", "handle"}:
            return f"{first.lower()}_{last.lower()}{record_index}"
        if token_set & {"company", "org", "organization", "employer"}:
            return self._rng.choice(_COMPANIES)
        if fname in {"name", "fullname", "full_name", "displayname", "display_name", "author", "owner"}:
            return f"{first} {last}"
        if token_set & {"phone", "mobile", "tel", "telephone"}:
            return f"+1-555-{self._rng.randint(100, 999)}-{self._rng.randint(1000, 9999)}"
        if token_set & {"avatar", "photo", "image", "thumbnail", "icon", "picture"}:
            return f"https://cdn.example.com/media/{fname}_{record_index}.png"
        if token_set & {"url", "link", "website", "href", "uri"}:
            return f"https://example.com/resource/{record_index}"
        if "city" in token_set:
            return self._rng.choice(_CITIES)
        if "country" in token_set:
            return self._rng.choice(_COUNTRIES)
        if "state" in token_set and not (token_set & {"order", "task", "job", "workflow", "payment"}):
            return self._rng.choice(_STATES)
        if token_set & {"address", "street"}:
            return f"{self._rng.randint(100, 999)} Market Street"
        if token_set & {"zip", "zipcode", "postal", "postcode"}:
            return f"{self._rng.randint(10000, 99999)}"
        if "currency" in token_set:
            return self._rng.choice(["USD", "EUR", "VND", "GBP", "JPY"])
        if token_set & {"status", "state"}:
            return self._rng.choice(_ORDER_STATUSES if "order" in token_set else _STATUSES)
        if "role" in token_set:
            return self._rng.choice(_ROLES)
        if token_set & {"token", "jwt"}:
            return f"mirage_tok_{self._rng.getrandbits(48):012x}"
        if "slug" in token_set:
            adj = self._rng.choice(_ADJECTIVES).lower()
            noun = self._rng.choice(_NOUNS).lower().replace(" ", "-")
            return f"{adj}-{noun}-{record_index}"
        if token_set & {"title", "subject", "headline", "product"}:
            return f"{self._rng.choice(_ADJECTIVES)} {self._rng.choice(_NOUNS)}"
        if token_set & {"desc", "description", "summary", "bio", "body", "content", "note", "message"}:
            return f"Sample description for item #{record_index} generated by mirage."
        if token_set & {"date", "time", "at", "created", "updated", "timestamp", "expires", "birthday", "dob"}:
            base = datetime.datetime(2026, 1, 15, 9, 30, 0, tzinfo=datetime.timezone.utc)
            delta = datetime.timedelta(days=record_index * 3, hours=self._rng.randint(0, 23))
            dt = base + delta
            if "date" in token_set and not (token_set & {"time", "at", "timestamp"}):
                return dt.date().isoformat()
            return dt.isoformat().replace("+00:00", "Z")
        if token_set & {"color", "colour"}:
            return self._rng.choice(["#2563eb", "#16a34a", "#d97706", "#dc2626", "#7c3aed"])
        if token_set & {"sku", "code"}:
            return f"SKU-{1000 + record_index}"
        return f"{fname}_{record_index}"

    def generate_model(
        self,
        model: ModelSpec,
        models: dict[str, ModelSpec],
        depth: int = 0,
        record_index: int = 1,
    ) -> dict[str, Any]:
        record: dict[str, Any] = {}
        for fname, fspec in model.fields.items():
            record[fname] = self.generate_field_value(fspec, models, depth=depth, record_index=record_index)
        # Only inject a synthetic `id` on top-level records that lack any primary-key field
        if depth == 0 and not any(k in record for k in ("id", "_id", "uuid")):
            record = {"id": record_index, **record}
        return record

    def generate_generic_record(self, collection: str, record_index: int = 1) -> dict[str, Any]:
        """Fallback realistic record when no explicit model was found for a collection."""
        col = collection.lower()
        now_dt = datetime.datetime(2026, 2, 1, 10, 0, 0, tzinfo=datetime.timezone.utc) + datetime.timedelta(days=record_index)
        iso = now_dt.isoformat().replace("+00:00", "Z")

        if any(k in col for k in ("user", "member", "customer", "author", "account", "profile", "people")):
            first = _FIRST_NAMES[(record_index - 1) % len(_FIRST_NAMES)]
            last = _LAST_NAMES[(record_index - 1) % len(_LAST_NAMES)]
            return {
                "id": record_index,
                "name": f"{first} {last}",
                "email": f"{first.lower()}.{last.lower()}{record_index}@example.com",
                "role": _ROLES[record_index % len(_ROLES)],
                "active": True,
                "createdAt": iso,
            }
        if any(k in col for k in ("order", "invoice", "payment", "cart", "checkout")):
            return {
                "id": record_index,
                "orderNumber": f"ORD-{1000 + record_index}",
                "status": _ORDER_STATUSES[record_index % len(_ORDER_STATUSES)],
                "total": round(self._rng.uniform(19.99, 299.99), 2),
                "currency": "USD",
                "createdAt": iso,
            }
        if any(k in col for k in ("product", "item", "catalog", "sku", "goods")):
            return {
                "id": record_index,
                "name": f"{self._rng.choice(_ADJECTIVES)} {self._rng.choice(_NOUNS)}",
                "sku": f"SKU-{1000 + record_index}",
                "price": round(self._rng.uniform(14.99, 249.99), 2),
                "inStock": True,
                "createdAt": iso,
            }
        if any(k in col for k in ("post", "article", "blog", "comment", "note", "task", "todo", "issue", "ticket")):
            return {
                "id": record_index,
                "title": f"{self._rng.choice(_ADJECTIVES)} {col.rstrip('s').title()} #{record_index}",
                "status": _STATUSES[record_index % len(_STATUSES)],
                "completed": bool(record_index % 2 == 0),
                "createdAt": iso,
            }
        return {
            "id": record_index,
            "name": f"{col.rstrip('s').title()} {record_index}",
            "status": _STATUSES[record_index % len(_STATUSES)],
            "createdAt": iso,
        }
