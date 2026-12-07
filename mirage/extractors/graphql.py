"""GraphQL query, mutation, and subscription extractor (.graphql, .gql, and inline blocks)."""

from __future__ import annotations

import re
from typing import Any

from ..models import GraphQLOp
from .common import extract_balanced, line_number_at, strip_comments

# Inline template literal gql`...` / graphql`...` (JS/TS/Vue/Svelte)
_INLINE_BACKTICK_GQL_RE = re.compile(
    r"\b(?:gql|graphql)\s*`([\s\S]{1,8000}?)`",
    re.MULTILINE,
)

# Inline call gql("...") / gql("""...""") / graphql('...') (Python/Dart/Swift/Kotlin)
_INLINE_CALL_GQL_RE = re.compile(
    r"\b(?:gql|graphql)\s*\(\s*(?:r?\"\"\"([\s\S]{1,8000}?)\"\"\"|r?'''([\s\S]{1,8000}?)'''|\"([^\"]{1,4000})\"|'([^']{1,4000})')\s*\)",
    re.MULTILINE,
)

# Operation header: `query Name($a: Int) {` or `mutation {` or shorthand `{`
_OP_HEADER_RE = re.compile(
    r"\b(query|mutation|subscription)\s*(?:([A-Za-z_][A-Za-z0-9_]*)\s*)?(?:\(([^)]*)\)\s*)?\{",
    re.MULTILINE,
)


def parse_selection_set(body: str) -> dict[str, Any]:
    """
    Parse a GraphQL selection set into a nested dict mapping field/alias names to either:
      - None (for scalar leaf fields)
      - dict (for nested object selection sets)
    Skips fragments (`...Frag`, `... on Type { ... }`) and extracts inner fields cleanly.
    """
    fields: dict[str, Any] = {}
    i = 0
    n = len(body)

    while i < n:
        # Skip whitespace and commas
        while i < n and body[i] in " \t\r\n,":
            i += 1
        if i >= n:
            break

        # Fragment spread or inline fragment: `...Frag` or `... on Type { ... }`
        if body[i : i + 3] == "...":
            i += 3
            while i < n and body[i] in " \t\r\n":
                i += 1
            if body[i : i + 2] == "on" and (i + 2 >= n or not body[i + 2].isalnum()):
                i += 2
                # Skip type name up to `{`
                brace = body.find("{", i)
                if brace == -1:
                    break
                inner, close_pos = extract_balanced(body, brace, "{", "}", max_len=8000)
                if close_pos == -1:
                    break
                fields.update(parse_selection_set(inner))
                i = close_pos + 1
                continue
            # Named fragment spread `...UserFields` -> skip identifier
            while i < n and (body[i].isalnum() or body[i] == "_"):
                i += 1
            continue

        # Parse identifier (possibly alias: realField)
        m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)", body[i:])
        if not m:
            i += 1
            continue
        ident = m.group(1)
        i += m.end()

        while i < n and body[i] in " \t\r\n":
            i += 1

        # Check for alias (`alias: fieldName`)
        alias = ident
        if i < n and body[i] == ":":
            i += 1
            while i < n and body[i] in " \t\r\n":
                i += 1
            m2 = re.match(r"([A-Za-z_][A-Za-z0-9_]*)", body[i:])
            if m2:
                ident = m2.group(1)
                i += m2.end()
            while i < n and body[i] in " \t\r\n":
                i += 1

        # Skip optional arguments `(...)`
        if i < n and body[i] == "(":
            _, close_p = extract_balanced(body, i, "(", ")", max_len=4000)
            i = (close_p + 1) if close_p != -1 else (i + 1)
            while i < n and body[i] in " \t\r\n":
                i += 1

        # Skip optional directives `@include(if: $x)`
        while i < n and body[i] == "@":
            i += 1
            while i < n and (body[i].isalnum() or body[i] == "_"):
                i += 1
            while i < n and body[i] in " \t\r\n":
                i += 1
            if i < n and body[i] == "(":
                _, close_p = extract_balanced(body, i, "(", ")", max_len=2000)
                i = (close_p + 1) if close_p != -1 else (i + 1)
                while i < n and body[i] in " \t\r\n":
                    i += 1

        # Optional nested selection set `{ ... }`
        sub_sel: dict[str, Any] | None = None
        if i < n and body[i] == "{":
            inner, close_b = extract_balanced(body, i, "{", "}", max_len=8000)
            if close_b != -1:
                sub_sel = parse_selection_set(inner)
                i = close_b + 1

        if ident != "__typename":
            fields[alias] = sub_sel

    return fields


def parse_graphql_operations(block: str) -> list[dict[str, Any]]:
    """
    Parse all GraphQL operations in a document (supporting named, anonymous, shorthand `{ ... }`,
    aliases, inline arguments, and nested selection sets).
    """
    cleaned = strip_comments(block, style="hash")
    results: list[dict[str, Any]] = []
    pos = 0
    n = len(cleaned)

    while pos < n:
        # Skip whitespace
        while pos < n and cleaned[pos] in " \t\r\n":
            pos += 1
        if pos >= n:
            break

        # Skip fragment definitions (`fragment Foo on Bar { ... }`)
        if re.match(r"fragment\b", cleaned[pos:]):
            brace = cleaned.find("{", pos)
            if brace == -1:
                break
            _, close_b = extract_balanced(cleaned, brace, "{", "}", max_len=12000)
            pos = (close_b + 1) if close_b != -1 else n
            continue

        # Named or anonymous `query` / `mutation` / `subscription`
        hm = _OP_HEADER_RE.match(cleaned, pos)
        if hm:
            op_type = hm.group(1).lower()
            op_name = hm.group(2) or ""
            vars_raw = hm.group(3) or ""
            open_brace = hm.end() - 1
            start_offset = hm.start()
        elif cleaned[pos] == "{":
            # Shorthand anonymous query `{ users { id } }`
            op_type = "query"
            op_name = ""
            vars_raw = ""
            open_brace = pos
            start_offset = pos
        else:
            # Advance to next keyword or brace
            next_kw = _OP_HEADER_RE.search(cleaned, pos + 1)
            pos = next_kw.start() if next_kw else n
            continue

        op_body, close_brace = extract_balanced(cleaned, open_brace, "{", "}", max_len=12000)
        if close_brace == -1:
            break
        pos = close_brace + 1

        variables: dict[str, str] = {}
        for vm in re.finditer(r"\$([A-Za-z_][A-Za-z0-9_]*)\s*:\s*([A-Za-z0-9_\[\]!]+)", vars_raw):
            variables[vm.group(1)] = vm.group(2)

        # Extract root field (handling optional `alias: rootField(args) { ... }`)
        rm = re.match(
            r"\s*(?:([A-Za-z_][A-Za-z0-9_]*)\s*:\s*)?([A-Za-z_][A-Za-z0-9_]*)",
            op_body,
        )
        if not rm:
            continue
        root_alias = rm.group(1) or rm.group(2)
        root_field = rm.group(2)
        cursor = rm.end()

        # Optional inline arguments `(id: "2", limit: 10)`
        inline_args: dict[str, Any] = {}
        while cursor < len(op_body) and op_body[cursor] in " \t\r\n":
            cursor += 1
        if cursor < len(op_body) and op_body[cursor] == "(":
            args_str, close_p = extract_balanced(op_body, cursor, "(", ")", max_len=4000)
            if close_p != -1:
                cursor = close_p + 1
                for am in re.finditer(
                    r"([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(?:\"([^\"]*)\"|'([^']*)'|(-?\d+(?:\.\d+)?)|(true|false))",
                    args_str,
                ):
                    ak = am.group(1)
                    if am.group(2) is not None:
                        inline_args[ak] = am.group(2)
                    elif am.group(3) is not None:
                        inline_args[ak] = am.group(3)
                    elif am.group(4) is not None:
                        inline_args[ak] = float(am.group(4)) if "." in am.group(4) else int(am.group(4))
                    elif am.group(5) is not None:
                        inline_args[ak] = am.group(5) == "true"

        while cursor < len(op_body) and op_body[cursor] in " \t\r\n":
            cursor += 1

        selection_tree: dict[str, Any] = {}
        if cursor < len(op_body) and op_body[cursor] == "{":
            sel_inner, close_s = extract_balanced(op_body, cursor, "{", "}", max_len=8000)
            if close_s != -1:
                selection_tree = parse_selection_set(sel_inner)

        results.append(
            {
                "op_type": op_type,
                "name": op_name or root_field,
                "root_field": root_field,
                "root_alias": root_alias,
                "inline_args": inline_args,
                "selection_tree": selection_tree,
                "selection_fields": list(selection_tree.keys()),
                "variables": variables,
                "offset": start_offset,
            }
        )

    return results


def _parse_gql_block(block: str, source_file: str, base_offset: int, full_text: str) -> list[GraphQLOp]:
    ops: list[GraphQLOp] = []
    for parsed in parse_graphql_operations(block):
        ops.append(
            GraphQLOp(
                op_type=parsed["op_type"],
                name=parsed["name"],
                root_field=parsed["root_field"],
                selection_fields=parsed["selection_fields"],
                variables=parsed["variables"],
                source_file=source_file,
                line_number=line_number_at(full_text, base_offset + parsed["offset"]),
            )
        )
    return ops


def extract_graphql(text: str, source_file: str) -> list[GraphQLOp]:
    """Extract GraphQL operations from standalone .graphql/.gql files or inline gql blocks."""
    low = source_file.lower()
    if low.endswith((".graphql", ".gql")):
        return _parse_gql_block(text, source_file, 0, text)

    ops: list[GraphQLOp] = []
    for m in _INLINE_BACKTICK_GQL_RE.finditer(text):
        ops.extend(_parse_gql_block(m.group(1), source_file, m.start(1), text))
    for m in _INLINE_CALL_GQL_RE.finditer(text):
        for g_idx in (1, 2, 3, 4):
            if m.group(g_idx) is not None:
                ops.extend(_parse_gql_block(m.group(g_idx), source_file, m.start(g_idx), text))
                break
    return ops
