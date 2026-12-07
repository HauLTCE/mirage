"""Core data structures (Intermediate Representation) for Mirage."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class FieldSpec:
    """Represents a single field in an inferred data schema."""

    name: str
    field_type: str = "string"  # string, integer, number, boolean, array, object, null, any
    nullable: bool = False
    optional: bool = False
    items_type: str | None = None
    ref_model: str | None = None
    enum_values: list[Any] = field(default_factory=list)
    example: Any = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "type": self.field_type,
        }
        if self.nullable:
            data["nullable"] = True
        if self.optional:
            data["optional"] = True
        if self.items_type:
            data["items_type"] = self.items_type
        if self.ref_model:
            data["ref_model"] = self.ref_model
        if self.enum_values:
            data["enum"] = list(self.enum_values)
        if self.example is not None:
            data["example"] = self.example
        return data


@dataclass
class ModelSpec:
    """Represents an inferred data model (TS interface, Dart class, Swift struct, etc.)."""

    name: str
    fields: dict[str, FieldSpec] = field(default_factory=dict)
    source_file: str = ""
    language: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "language": self.language,
            "source_file": self.source_file,
            "fields": {k: v.to_dict() for k, v in self.fields.items()},
        }


@dataclass
class EndpointSpec:
    """Represents a single discovered HTTP API endpoint."""

    method: str
    path: str  # Normalized path, e.g. /api/users/:id
    collection: str = ""  # Inferred resource collection, e.g. users
    is_collection: bool = False  # True if returns a list of items
    is_item: bool = False  # True if targets a single item by :id
    path_params: list[str] = field(default_factory=list)
    query_params: list[str] = field(default_factory=list)
    request_model: str | None = None
    response_model: str | None = None
    response_fields: dict[str, FieldSpec] = field(default_factory=dict)
    request_fields: dict[str, FieldSpec] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    requires_auth: bool = False
    status_code: int = 200
    static_response: Any = None
    source_file: str = ""
    line_number: int = 0
    ecosystem: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return (self.method.upper(), self.path)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "method": self.method,
            "path": self.path,
            "collection": self.collection,
            "is_collection": self.is_collection,
            "is_item": self.is_item,
            "path_params": list(self.path_params),
            "query_params": list(self.query_params),
            "request_model": self.request_model,
            "response_model": self.response_model,
            "requires_auth": self.requires_auth,
            "status_code": self.status_code,
            "source_file": self.source_file,
            "line_number": self.line_number,
            "ecosystem": self.ecosystem,
        }
        if self.headers:
            data["headers"] = dict(self.headers)
        if self.static_response is not None:
            data["static_response"] = self.static_response
        return data


@dataclass
class GraphQLOp:
    """Represents a discovered GraphQL query, mutation, or subscription."""

    op_type: str  # query, mutation, or subscription
    name: str
    root_field: str
    selection_fields: list[str] = field(default_factory=list)
    variables: dict[str, str] = field(default_factory=dict)
    source_file: str = ""
    line_number: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "op_type": self.op_type,
            "name": self.name,
            "root_field": self.root_field,
            "selection_fields": list(self.selection_fields),
            "variables": dict(self.variables),
            "source_file": self.source_file,
            "line_number": self.line_number,
        }


@dataclass
class ScanResult:
    """Aggregated output of scanning a codebase."""

    root_dir: str
    files_scanned: int = 0
    ecosystems_detected: list[str] = field(default_factory=list)
    endpoints: list[EndpointSpec] = field(default_factory=list)
    models: dict[str, ModelSpec] = field(default_factory=dict)
    graphql_ops: list[GraphQLOp] = field(default_factory=list)
    graphql_endpoint: str = "/graphql"
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "root_dir": self.root_dir,
            "files_scanned": self.files_scanned,
            "ecosystems_detected": sorted(set(self.ecosystems_detected)),
            "endpoint_count": len(self.endpoints),
            "model_count": len(self.models),
            "graphql_op_count": len(self.graphql_ops),
            "graphql_endpoint": self.graphql_endpoint,
            "endpoints": [ep.to_dict() for ep in self.endpoints],
            "models": {k: v.to_dict() for k, v in self.models.items()},
            "graphql_ops": [op.to_dict() for op in self.graphql_ops],
            "warnings": list(self.warnings),
        }


@dataclass
class RouteOverride:
    """Custom route override defined in mirage.json."""

    method: str
    path: str
    status: int = 200
    response: Any = None
    headers: dict[str, str] = field(default_factory=dict)
    delay_ms: int = 0
    requires_auth: bool | None = None  # None inherits global config.require_auth


@dataclass
class MirageConfig:
    """Optional project configuration loaded from mirage.json."""

    host: str = "127.0.0.1"
    port: int = 8080
    seed: int = 42
    initial_count: int = 5
    delay_ms: int = 0
    error_rate: float = 0.0
    cors: bool = True
    cors_origin: str = "*"
    require_auth: bool = False
    auth_token: str | None = None
    base_prefix: str = ""
    graphql_endpoint: str = "/graphql"
    ignore_dirs: list[str] = field(default_factory=list)
    routes: list[RouteOverride] = field(default_factory=list)
    seed_data: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    max_body_bytes: int = 10 * 1024 * 1024  # 10 MB request body cap
    default_page_limit: int = 20
    allow_admin_remote: bool = False
