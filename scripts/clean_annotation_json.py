#!/usr/bin/env python3
"""Conservatively normalize a nested annotation JSON file."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any


ZERO_WIDTH_CHARACTERS = str.maketrans(
    "",
    "",
    "\u180e\u200b\u200c\u200d\u2060\ufeff",
)
WHITESPACE_RE = re.compile(r"\s+")

REQUIRED_CASE_FIELDS = (
    "case_id",
    "category",
    "query",
    "claim_cards",
    "relations",
    "local_relations_G_Rt_reference_only",
    "reference_pool",
    "minimal_solutions",
    "z",
    "target_answer",
    "R_T",
    "rationale",
)
REQUIRED_QUERY_FIELDS = ("text", "time")
REQUIRED_CLAIM_FIELDS = (
    "claim_id",
    "evidence_id",
    "text",
    "source",
    "published_at",
    "version",
    "validity_interval",
    "valid_at_query_time",
    "evidence_text",
    "conditions",
    "stance",
    "stance_reference",
    "status",
    "role",
)
REQUIRED_RELATION_FIELDS = ("from", "to", "type")


class CleaningError(Exception):
    """Base class for expected input, validation, and output failures."""


class DuplicateKeyError(CleaningError):
    """Raised when a JSON object contains the same key more than once."""

    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__(f"duplicate JSON object key: {key!r}")


class InvalidConstantError(CleaningError):
    """Raised for non-standard JSON constants such as NaN and Infinity."""

    def __init__(self, value: str) -> None:
        self.value = value
        super().__init__(f"invalid JSON constant: {value}")


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Conservatively normalize string values in a nested annotation JSON "
            "file without changing field names or structure."
        )
    )
    parser.add_argument("input", type=Path, metavar="INPUT_JSON")
    parser.add_argument("output", type=Path, metavar="OUTPUT_JSON")
    return parser.parse_args(argv)


def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError(key)
        result[key] = value
    return result


def reject_constant(value: str) -> None:
    raise InvalidConstantError(value)


def clean_string(value: str) -> str:
    value = unicodedata.normalize("NFC", value)
    value = value.translate(ZERO_WIDTH_CHARACTERS)
    return WHITESPACE_RE.sub(" ", value).strip()


def clean_value(node: Any) -> Any:
    if isinstance(node, str):
        return clean_string(node)
    if isinstance(node, list):
        return [clean_value(item) for item in node]
    if isinstance(node, dict):
        return {key: clean_value(value) for key, value in node.items()}
    return node


def object_path(path: str, key: str) -> str:
    return f"{path}.{key}"


def array_path(path: str, index: int) -> str:
    return f"{path}[{index}]"


def require_object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CleaningError(f"{path}: expected object, got {type(value).__name__}")
    return value


def require_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise CleaningError(f"{path}: expected list, got {type(value).__name__}")
    return value


def require_required_fields(
    value: dict[str, Any],
    required_fields: tuple[str, ...],
    path: str,
) -> None:
    missing = [field for field in required_fields if field not in value]
    if missing:
        raise CleaningError(
            f"{path}: missing required field(s): {', '.join(missing)}"
        )


def require_nonempty_string(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise CleaningError(f"{path}: expected string, got {type(value).__name__}")
    if not value:
        raise CleaningError(f"{path}: string must not be empty")
    return value


def require_string_list(value: Any, path: str) -> list[str]:
    items = require_list(value, path)
    for index, item in enumerate(items):
        require_nonempty_string(item, array_path(path, index))
    return items


def validate_relations(
    relations: list[Any],
    path: str,
    claim_ids: set[str],
) -> None:
    for index, relation_value in enumerate(relations):
        relation_path = array_path(path, index)
        relation = require_object(relation_value, relation_path)
        require_required_fields(
            relation,
            REQUIRED_RELATION_FIELDS,
            relation_path,
        )
        for field in REQUIRED_RELATION_FIELDS:
            require_nonempty_string(
                relation[field],
                object_path(relation_path, field),
            )
        for field in ("from", "to"):
            claim_id = relation[field]
            if claim_id not in claim_ids:
                raise CleaningError(
                    f"{object_path(relation_path, field)}: unknown claim_id "
                    f"{claim_id!r}"
                )


def validate_case(
    case_value: Any,
    path: str,
    seen_case_ids: dict[str, str],
) -> None:
    case = require_object(case_value, path)
    require_required_fields(case, REQUIRED_CASE_FIELDS, path)

    case_id = require_nonempty_string(case["case_id"], object_path(path, "case_id"))
    if case_id in seen_case_ids:
        raise CleaningError(
            f"{object_path(path, 'case_id')}: duplicate case_id {case_id!r}; "
            f"first defined at {seen_case_ids[case_id]}"
        )
    seen_case_ids[case_id] = object_path(path, "case_id")

    for field in ("category", "z", "rationale"):
        require_nonempty_string(case[field], object_path(path, field))

    query = require_object(case["query"], object_path(path, "query"))
    query_path = object_path(path, "query")
    require_required_fields(query, REQUIRED_QUERY_FIELDS, query_path)
    for field in REQUIRED_QUERY_FIELDS:
        require_nonempty_string(query[field], object_path(query_path, field))

    claim_cards = require_list(
        case["claim_cards"],
        object_path(path, "claim_cards"),
    )
    claim_ids: set[str] = set()
    claim_paths: dict[str, str] = {}
    claim_cards_path = object_path(path, "claim_cards")
    for index, claim_value in enumerate(claim_cards):
        claim_path = array_path(claim_cards_path, index)
        claim = require_object(claim_value, claim_path)
        require_required_fields(claim, REQUIRED_CLAIM_FIELDS, claim_path)

        claim_id = require_nonempty_string(
            claim["claim_id"],
            object_path(claim_path, "claim_id"),
        )
        if claim_id in claim_ids:
            raise CleaningError(
                f"{object_path(claim_path, 'claim_id')}: duplicate claim_id "
                f"{claim_id!r}; first defined at {claim_paths[claim_id]}"
            )
        claim_ids.add(claim_id)
        claim_paths[claim_id] = object_path(claim_path, "claim_id")

        for field in (
            "evidence_id",
            "text",
            "source",
            "published_at",
            "version",
            "validity_interval",
            "evidence_text",
            "stance",
            "stance_reference",
            "status",
            "role",
        ):
            require_nonempty_string(claim[field], object_path(claim_path, field))

        if not isinstance(claim["valid_at_query_time"], bool):
            raise CleaningError(
                f"{object_path(claim_path, 'valid_at_query_time')}: "
                "expected boolean"
            )
        require_string_list(
            claim["conditions"],
            object_path(claim_path, "conditions"),
        )

    relations_path = object_path(path, "relations")
    validate_relations(
        require_list(case["relations"], relations_path),
        relations_path,
        claim_ids,
    )

    local_relations_path = object_path(
        path,
        "local_relations_G_Rt_reference_only",
    )
    validate_relations(
        require_list(case["local_relations_G_Rt_reference_only"], local_relations_path),
        local_relations_path,
        claim_ids,
    )

    reference_pool_path = object_path(path, "reference_pool")
    reference_pool = require_string_list(
        case["reference_pool"],
        reference_pool_path,
    )
    for index, claim_id in enumerate(reference_pool):
        if claim_id not in claim_ids:
            raise CleaningError(
                f"{array_path(reference_pool_path, index)}: unknown claim_id "
                f"{claim_id!r}"
            )

    minimal_solutions_path = object_path(path, "minimal_solutions")
    minimal_solutions = require_list(
        case["minimal_solutions"],
        minimal_solutions_path,
    )
    for solution_index, solution_value in enumerate(minimal_solutions):
        solution_path = array_path(minimal_solutions_path, solution_index)
        solution = require_string_list(solution_value, solution_path)
        for claim_index, claim_id in enumerate(solution):
            if claim_id not in claim_ids:
                raise CleaningError(
                    f"{array_path(solution_path, claim_index)}: unknown claim_id "
                    f"{claim_id!r}"
                )

    target_answer_path = object_path(path, "target_answer")
    target_answer = require_object(case["target_answer"], target_answer_path)
    require_nonempty_string(
        target_answer.get("type"),
        object_path(target_answer_path, "type"),
    )
    require_list(case["R_T"], object_path(path, "R_T"))


def validate_document(document: Any) -> None:
    root = require_object(document, "$")
    if "seed_cases" not in root:
        raise CleaningError("$: missing required field: seed_cases")

    seed_cases = require_list(root["seed_cases"], "$.seed_cases")
    if not seed_cases:
        raise CleaningError("$.seed_cases: list must not be empty")

    seen_case_ids: dict[str, str] = {}
    for index, case in enumerate(seed_cases):
        validate_case(case, array_path("$.seed_cases", index), seen_case_ids)


def load_json(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CleaningError(
            f"{path}: input is not valid UTF-8 at byte {exc.start}"
        ) from exc
    except OSError as exc:
        raise CleaningError(f"{path}: cannot read input: {exc}") from exc

    try:
        return json.loads(
            text,
            object_pairs_hook=reject_duplicate_keys,
            parse_constant=reject_constant,
        )
    except DuplicateKeyError:
        raise
    except InvalidConstantError:
        raise
    except json.JSONDecodeError as exc:
        raise CleaningError(
            f"{path}: invalid JSON at line {exc.lineno}, column {exc.colno}: "
            f"{exc.msg}"
        ) from exc


def write_json_atomic(path: Path, document: Any) -> None:
    output_path = path.resolve(strict=False)
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CleaningError(
            f"{output_path}: cannot create output directory: {exc}"
        ) from exc

    temporary_path: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            dir=output_path.parent,
            prefix=f".{output_path.name}.",
            suffix=".tmp",
        )
        temporary_path = Path(temporary_name)
        with os.fdopen(
            descriptor,
            "w",
            encoding="utf-8",
            newline="\n",
        ) as handle:
            json.dump(document, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, output_path)
    except Exception as exc:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
        if not isinstance(exc, OSError):
            raise CleaningError(
                f"{output_path}: cannot serialize output: {exc}"
            ) from exc
        raise CleaningError(f"{output_path}: cannot write output: {exc}") from exc


def clean_file(input_path: Path, output_path: Path) -> None:
    resolved_input = input_path.resolve(strict=False)
    resolved_output = output_path.resolve(strict=False)
    if resolved_input == resolved_output:
        raise CleaningError("input and output must be different files")

    document = load_json(resolved_input)
    cleaned = clean_value(document)
    validate_document(cleaned)
    write_json_atomic(resolved_output, cleaned)


def main(argv: list[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    try:
        clean_file(arguments.input, arguments.output)
    except CleaningError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(f"Wrote cleaned JSON to {arguments.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
