"""Directory scanner and route-to-model linker for Mirage."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable

from .extractors import GRAPHQL_SCAN_EXTS, extract_graphql, get_extractor_for_path
from .extractors.common import singularize
from .models import EndpointSpec, GraphQLOp, ModelSpec, ScanResult

DEFAULT_IGNORE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "bower_components",
    "dist",
    "build",
    "out",
    ".next",
    ".nuxt",
    ".svelte-kit",
    ".astro",
    ".turbo",
    ".cache",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "env",
    "target",
    "bin",
    "obj",
    "Pods",
    ".dart_tool",
    ".gradle",
    "coverage",
    ".mirage",
    ".idea",
    ".vscode",
    ".tox",
}

MAX_FILE_BYTES = 1_500_000  # 1.5 MB guard against giant bundled/minified files


def _iter_source_files(
    root: Path,
    extra_ignore: Iterable[str] = (),
    warnings: list[str] | None = None,
) -> Iterable[Path]:
    ignore_names: set[str] = set(DEFAULT_IGNORE_DIRS)
    ignore_rel_paths: set[str] = set()
    for entry in extra_ignore:
        norm = entry.replace("\\", "/").strip("/")
        if "/" in norm:
            ignore_rel_paths.add(norm)
        elif norm:
            ignore_names.add(norm)

    if root.is_file():
        yield root
        return

    for dirpath, dirnames, filenames in os.walk(root):
        cur_rel = Path(dirpath).relative_to(root).as_posix()
        kept: list[str] = []
        for d in sorted(dirnames):
            if d in ignore_names:
                continue
            child_rel = d if cur_rel == "." else f"{cur_rel}/{d}"
            if child_rel in ignore_rel_paths:
                continue
            kept.append(d)
        dirnames[:] = kept

        for fname in sorted(filenames):
            if fname.endswith((".min.js", ".min.css", ".lock", "-lock.json")):
                continue
            fpath = Path(dirpath) / fname
            try:
                size = fpath.stat().st_size
                if size > MAX_FILE_BYTES:
                    if warnings is not None:
                        warnings.append(f"Skipped {fpath.relative_to(root)} ({size} bytes > {MAX_FILE_BYTES} limit)")
                    continue
            except OSError:
                continue
            yield fpath


def _match_model_for_collection(collection: str, models: dict[str, ModelSpec]) -> str | None:
    """Match a resource collection name (e.g. 'users', 'blog-posts') to a discovered model."""
    if not collection or not models:
        return None
    norm_col = collection.replace("-", "").replace("_", "").lower()
    sing_col = singularize(collection).replace("-", "").replace("_", "").lower()

    # Exact / singular match first
    for mname in models:
        m_low = mname.replace("_", "").lower()
        if m_low in {norm_col, sing_col}:
            return mname

    # Common suffixes: UserDto, UserModel, UserResponse, UserItem
    for mname in models:
        m_low = mname.replace("_", "").lower()
        for suffix in ("dto", "model", "response", "item", "entity", "record", "data"):
            if m_low == f"{sing_col}{suffix}" or m_low == f"{norm_col}{suffix}":
                return mname

    return None


def _has_prefix(path: str, prefix: str) -> bool:
    """Check segment-boundary prefix match so '/api' does not falsely match '/apikeys'."""
    return path == prefix or path.startswith(prefix + "/")


def scan_project(
    path: str | Path,
    ignore_dirs: Iterable[str] = (),
    base_prefix: str = "",
) -> ScanResult:
    """Scan a project directory or single file and return a unified ScanResult."""
    root = Path(path).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Path does not exist: {path}")

    result = ScanResult(root_dir=str(root))
    merged_endpoints: dict[tuple[str, str], EndpointSpec] = {}
    all_models: dict[str, ModelSpec] = {}
    all_gql: dict[tuple[str, str, str], GraphQLOp] = {}
    ecosystems: set[str] = set()

    for fpath in _iter_source_files(root, extra_ignore=ignore_dirs, warnings=result.warnings):
        extractor = get_extractor_for_path(fpath)
        is_gql_candidate = fpath.suffix.lower() in GRAPHQL_SCAN_EXTS
        if not extractor and not is_gql_candidate:
            continue

        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            result.warnings.append(f"Could not read {fpath}: {exc}")
            continue

        result.files_scanned += 1
        rel_path = str(fpath.relative_to(root)) if root.is_dir() else fpath.name

        if extractor:
            eps, models = extractor(text, rel_path)
            for mname, mspec in models.items():
                if mname not in all_models:
                    all_models[mname] = mspec
                else:
                    # Merge missing fields from duplicate model definitions instead of discarding them
                    existing_model = all_models[mname]
                    for fname, fspec in mspec.fields.items():
                        if fname not in existing_model.fields:
                            existing_model.fields[fname] = fspec
                    if existing_model.source_file != mspec.source_file:
                        result.warnings.append(
                            f"Merged duplicate model '{mname}' from {mspec.source_file} into {existing_model.source_file}"
                        )
            for ep in eps:
                if base_prefix:
                    pref = "/" + base_prefix.strip("/")
                    if pref != "/" and not _has_prefix(ep.path, pref):
                        ep.path = pref + ep.path
                ecosystems.add(ep.ecosystem)
                key = ep.key
                if key not in merged_endpoints:
                    merged_endpoints[key] = ep
                else:
                    existing = merged_endpoints[key]
                    for qp in ep.query_params:
                        if qp not in existing.query_params:
                            existing.query_params.append(qp)
                    if ep.requires_auth:
                        existing.requires_auth = True
                    if ep.response_model and not existing.response_model:
                        existing.response_model = ep.response_model
                    if ep.request_model and not existing.request_model:
                        existing.request_model = ep.request_model
                    if ep.is_collection and not existing.is_collection and existing.method == "GET" and not existing.is_item:
                        existing.is_collection = True
                    if ep.headers:
                        existing.headers.update(ep.headers)
                    if ep.static_response is not None and existing.static_response is None:
                        existing.static_response = ep.static_response

        if is_gql_candidate:
            ops = extract_graphql(text, rel_path)
            for op in ops:
                ecosystems.add("graphql")
                gkey = (op.op_type, op.name, op.root_field)
                if gkey not in all_gql:
                    all_gql[gkey] = op

    # Link endpoints to discovered models
    for ep in merged_endpoints.values():
        if not ep.response_model:
            ep.response_model = _match_model_for_collection(ep.collection, all_models)
        elif ep.response_model not in all_models:
            target_low = ep.response_model.lower()
            for mname in all_models:
                if mname.lower() == target_low:
                    ep.response_model = mname
                    break

        if ep.method in {"POST", "PUT", "PATCH"} and not ep.request_model:
            ep.request_model = ep.response_model

    result.models = dict(sorted(all_models.items()))
    result.endpoints = sorted(merged_endpoints.values(), key=lambda e: (e.path, e.method))
    result.graphql_ops = sorted(all_gql.values(), key=lambda o: (o.op_type, o.name))
    result.ecosystems_detected = sorted(ecosystems)
    return result
