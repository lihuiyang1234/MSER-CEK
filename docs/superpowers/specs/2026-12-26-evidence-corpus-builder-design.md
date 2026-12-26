# Evidence Corpus Builder Design

## Goal

Create a Python standard-library command-line script that projects unique
evidence chunks from the cleaned nested annotation JSON into a Qdrant-ready
JSONL corpus while keeping all Gold information in a separate mapping file.

## Command-Line Interface

```powershell
python scripts\build_evidence_corpus.py <input.json> <output-directory>
```

The script creates the output directory when needed and writes:

```text
cleaned_evidence.jsonl
evidence_claim_map.jsonl
```

## Input and Grouping

The input must be the cleaned nested JSON containing a non-empty `seed_cases`
list. Claim cards are grouped by `(case_id, evidence_id)`.

Within each group, the script verifies that every claim card has identical
values for:

- `evidence_text`
- `source`
- `published_at`
- `version`
- `validity_interval`

Claim IDs from the group are preserved in their original order.

## Evidence Output

Each line of `cleaned_evidence.jsonl` contains:

```json
{
  "point_id": "deterministic UUID5",
  "chunk_id": "seed_001__e1",
  "case_id": "seed_001",
  "evidence_id": "e1",
  "text": "evidence text",
  "source": "source",
  "published_at": "YYYY-MM-DD",
  "version": "version",
  "validity_interval": "validity interval",
  "content_sha256": "SHA256 of UTF-8 text"
}
```

The chunk ID is composed from `case_id` and `evidence_id`. The point ID is a
deterministic UUID5 derived from the chunk ID. Evidence output is sorted by
`(case_id, evidence_id)`.

No claim interpretation, stance, relation, minimal solution, final status, or
target answer enters the evidence output.

## Mapping Output

Each line of `evidence_claim_map.jsonl` contains:

```json
{
  "point_id": "deterministic UUID5",
  "chunk_id": "seed_001__e1",
  "case_id": "seed_001",
  "evidence_id": "e1",
  "claim_ids": ["c1", "c2"]
}
```

This file is kept outside Qdrant and is used after retrieval to map retrieved
evidence back to claims.

## Validation

Before writing output, the script validates:

1. The input is valid UTF-8 JSON with no duplicate object keys.
2. The root contains a non-empty `seed_cases` list.
3. Case IDs are non-empty and unique.
4. Claim IDs are non-empty and unique within each case.
5. Evidence metadata fields are non-empty.
6. Evidence metadata agrees within every grouped evidence chunk.
7. Chunk IDs, point IDs, and evidence texts are globally unique.

Validation errors identify the relevant case, evidence ID, field, or chunk.

## Output and Failure Handling

JSONL files use UTF-8 without a BOM, compact JSON, `ensure_ascii=False`, and LF
line endings. Both outputs are fully constructed in memory before either file
is written. Each destination file is written through a temporary file and
atomically replaced.

If parsing, validation, or serialization fails, non-zero exit status is
returned and existing destination files remain untouched.

## Non-Goals

The script does not:

- modify the nested cleaned JSON;
- split evidence into smaller sentences;
- generate embeddings;
- connect to Qdrant;
- embed Gold fields in the evidence corpus;
- create or update a Qdrant collection.

## Acceptance Criteria

- The script runs with the Python standard library only.
- The current cleaned annotation file produces 33 evidence lines and 33 mapping
  lines.
- Evidence text, chunk ID, point ID, and content hash are unique.
- The Qdrant corpus contains no Gold fields.
- Repeated runs produce byte-identical JSONL files.
