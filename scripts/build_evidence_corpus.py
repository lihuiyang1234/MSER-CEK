#!/usr/bin/env python3
"""Build a Qdrant-ready evidence corpus from cleaned annotation JSON."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any


EVIDENCE_OUTPUT_NAME = "cleaned_evidence.jsonl"
MAPPING_OUTPUT_NAME = "evidence_claim_map.jsonl"
POINT_ID_NAMESPACE = uuid.uuid5(
    uuid.NAMESPACE_URL,
    "https://mser-cek/evidence-corpus/v1",
)

REQUIRED_CASE_FIELDS = ("case_id", "claim_cards")
REQUIRED_CLAIM_FIELDS = (
    "claim_id",
    "evidence_id",
    "evidence_text",
    "source",
    "published_at",
    "version",
    "validity_interval",
)
EVIDENCE_METADATA_FIELDS = (
    "evidence_text",
    "source",
    "published_at",
    "version",
    "validity_interval",
)


class CorpusError(Exception):
    """Base class for expected input, validation, and output failures."""


class DuplicateKeyError(CorpusError):
    """Raised when a JSON object contains the same key more than once."""

    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__(f"duplicate JSON object key: {key!r}")


class InvalidConstantError(CorpusError):
    """Raised for non-standard JSON constants such as NaN and Infinity."""

    def __init__(self, value: str) -> None:
        self.value = value
        super().__init__(f"invalid JSON constant: {value}")


@dataclass(frozen=True)
class EvidenceGroup:
    case_id: str
    evidence_id: str
    text: str
    source: str
    published_at: str
    version: str
    validity_interval: str
    claim_ids: tuple[str, ...]


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Export unique evidence chunks and a separate evidence-to-claim "
            "mapping from cleaned annotation JSON."
        )
    )
    parser.add_argument("input", type=Path, metavar="INPUT_JSON")
    parser.add_argument("output_directory", type=Path, metavar="OUTPUT_DIRECTORY")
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


def object_path(path: str, key: str) -> str:
    return f"{path}.{key}"


def array_path(path: str, index: int) -> str:
    return f"{path}[{index}]"


def require_object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CorpusError(f"{path}: expected object, got {type(value).__name__}")
    return value


def require_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise CorpusError(f"{path}: expected list, got {type(value).__name__}")
    return value


def require_required_fields(
    value: dict[str, Any],
    required_fields: tuple[str, ...],
    path: str,
) -> None:
    missing = [field for field in required_fields if field not in value]
    if missing:
        raise CorpusError(
            f"{path}: missing required field(s): {', '.join(missing)}"
        )


def require_nonempty_string(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise CorpusError(f"{path}: expected string, got {type(value).__name__}")
    if not value:
        raise CorpusError(f"{path}: string must not be empty")
    return value


def load_json(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CorpusError(
            f"{path}: input is not valid UTF-8 at byte {exc.start}"
        ) from exc
    except OSError as exc:
        raise CorpusError(f"{path}: cannot read input: {exc}") from exc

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
        raise CorpusError(
            f"{path}: invalid JSON at line {exc.lineno}, column {exc.colno}: "
            f"{exc.msg}"
        ) from exc


def group_evidence(document: Any) -> list[EvidenceGroup]:
    root = require_object(document, "$")
    if "seed_cases" not in root:
        raise CorpusError("$: missing required field: seed_cases")

    seed_cases = require_list(root["seed_cases"], "$.seed_cases")
    if not seed_cases:
        raise CorpusError("$.seed_cases: list must not be empty")

    seen_case_ids: dict[str, str] = {}
    groups: dict[tuple[str, str], dict[str, Any]] = {}

    for case_index, case_value in enumerate(seed_cases):
        case_path = array_path("$.seed_cases", case_index)
        case = require_object(case_value, case_path)
        require_required_fields(case, REQUIRED_CASE_FIELDS, case_path)

        case_id = require_nonempty_string(
            case["case_id"],
            object_path(case_path, "case_id"),
        )
        if case_id in seen_case_ids:
            raise CorpusError(
                f"{object_path(case_path, 'case_id')}: duplicate case_id "
                f"{case_id!r}; first defined at {seen_case_ids[case_id]}"
            )
        seen_case_ids[case_id] = object_path(case_path, "case_id")

        claim_cards_path = object_path(case_path, "claim_cards")
        claim_cards = require_list(case["claim_cards"], claim_cards_path)
        seen_claim_ids: dict[str, str] = {}

        for card_index, card_value in enumerate(claim_cards):
            card_path = array_path(claim_cards_path, card_index)
            card = require_object(card_value, card_path)
            require_required_fields(card, REQUIRED_CLAIM_FIELDS, card_path)

            claim_id = require_nonempty_string(
                card["claim_id"],
                object_path(card_path, "claim_id"),
            )
            if claim_id in seen_claim_ids:
                raise CorpusError(
                    f"{object_path(card_path, 'claim_id')}: duplicate claim_id "
                    f"{claim_id!r} in case {case_id!r}; first defined at "
                    f"{seen_claim_ids[claim_id]}"
                )
            seen_claim_ids[claim_id] = object_path(card_path, "claim_id")

            evidence_id = require_nonempty_string(
                card["evidence_id"],
                object_path(card_path, "evidence_id"),
            )
            metadata = {
                field: require_nonempty_string(
                    card[field],
                    object_path(card_path, field),
                )
                for field in EVIDENCE_METADATA_FIELDS
            }

            key = (case_id, evidence_id)
            if key not in groups:
                groups[key] = {
                    **metadata,
                    "claim_ids": [claim_id],
                }
                continue

            existing = groups[key]
            for field in EVIDENCE_METADATA_FIELDS:
                if existing[field] != metadata[field]:
                    raise CorpusError(
                        f"{object_path(card_path, field)}: inconsistent {field} "
                        f"for case_id={case_id!r}, evidence_id={evidence_id!r}"
                    )
            existing["claim_ids"].append(claim_id)

    return [
        EvidenceGroup(
            case_id=case_id,
            evidence_id=evidence_id,
            text=groups[(case_id, evidence_id)]["evidence_text"],
            source=groups[(case_id, evidence_id)]["source"],
            published_at=groups[(case_id, evidence_id)]["published_at"],
            version=groups[(case_id, evidence_id)]["version"],
            validity_interval=groups[(case_id, evidence_id)][
                "validity_interval"
            ],
            claim_ids=tuple(groups[(case_id, evidence_id)]["claim_ids"]),
        )
        for case_id, evidence_id in sorted(groups)
    ]


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def build_rows(
    groups: list[EvidenceGroup],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    evidence_rows: list[dict[str, Any]] = []
    mapping_rows: list[dict[str, Any]] = []
    seen_chunk_ids: dict[str, tuple[str, str]] = {}
    seen_point_ids: dict[str, tuple[str, str]] = {}
    seen_texts: dict[str, tuple[str, str]] = {}
    seen_hashes: dict[str, tuple[str, str]] = {}

    for group in groups:
        key = (group.case_id, group.evidence_id)
        chunk_id = f"{group.case_id}__{group.evidence_id}"
        point_id = str(uuid.uuid5(POINT_ID_NAMESPACE, chunk_id))
        content_hash = sha256_text(group.text)

        for seen, label, value in (
            (seen_chunk_ids, "chunk_id", chunk_id),
            (seen_point_ids, "point_id", point_id),
            (seen_texts, "evidence_text", group.text),
            (seen_hashes, "content_sha256", content_hash),
        ):
            if value in seen:
                raise CorpusError(
                    f"duplicate {label} for {key!r}; first defined for {seen[value]!r}"
                )
            seen[value] = key

        evidence_rows.append(
            {
                "point_id": point_id,
                "chunk_id": chunk_id,
                "case_id": group.case_id,
                "evidence_id": group.evidence_id,
                "text": group.text,
                "source": group.source,
                "published_at": group.published_at,
                "version": group.version,
                "validity_interval": group.validity_interval,
                "content_sha256": content_hash,
            }
        )
        mapping_rows.append(
            {
                "point_id": point_id,
                "chunk_id": chunk_id,
                "case_id": group.case_id,
                "evidence_id": group.evidence_id,
                "claim_ids": list(group.claim_ids),
            }
        )

    return evidence_rows, mapping_rows


def serialize_jsonl(rows: list[dict[str, Any]]) -> bytes:
    try:
        content = "".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
            for row in rows
        )
        return content.encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise CorpusError(f"cannot serialize JSONL output: {exc}") from exc


def write_atomic_files(files: dict[Path, bytes]) -> None:
    staged: list[tuple[Path, Path]] = []
    try:
        for destination, content in files.items():
            destination.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(
                dir=destination.parent,
                prefix=f".{destination.name}.",
                suffix=".tmp",
            )
            temporary_path = Path(temporary_name)
            staged.append((destination, temporary_path))
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())

        for destination, temporary_path in staged:
            os.replace(temporary_path, destination)
    except OSError as exc:
        for _, temporary_path in staged:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise CorpusError(f"cannot write output files: {exc}") from exc


def build_evidence_corpus(input_path: Path, output_directory: Path) -> tuple[int, int]:
    resolved_input = input_path.resolve(strict=False)
    resolved_output_directory = output_directory.resolve(strict=False)
    evidence_path = resolved_output_directory / EVIDENCE_OUTPUT_NAME
    mapping_path = resolved_output_directory / MAPPING_OUTPUT_NAME

    if resolved_input in (evidence_path, mapping_path):
        raise CorpusError("output files must not replace the input file")

    document = load_json(resolved_input)
    groups = group_evidence(document)
    evidence_rows, mapping_rows = build_rows(groups)
    evidence_content = serialize_jsonl(evidence_rows)
    mapping_content = serialize_jsonl(mapping_rows)

    write_atomic_files(
        {
            evidence_path: evidence_content,
            mapping_path: mapping_content,
        }
    )
    return len(evidence_rows), len(mapping_rows)


def main(argv: list[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    try:
        evidence_count, mapping_count = build_evidence_corpus(
            arguments.input,
            arguments.output_directory,
        )
    except CorpusError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    evidence_path = arguments.output_directory / EVIDENCE_OUTPUT_NAME
    mapping_path = arguments.output_directory / MAPPING_OUTPUT_NAME
    print(
        f"Wrote {evidence_count} evidence rows to {evidence_path} and "
        f"{mapping_count} mapping rows to {mapping_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
