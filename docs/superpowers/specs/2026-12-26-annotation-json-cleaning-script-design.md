# Annotation JSON Cleaning Script Design

## Goal

Create a Python standard-library command-line script that conservatively
normalizes a complete nested annotation JSON file and writes a new UTF-8 JSON
file suitable for downstream vectorization and Qdrant ingestion.

## Command-Line Interface

```powershell
python scripts\clean_annotation_json.py <input.json> <output.json>
```

The input and output paths are required positional arguments. The script
creates the output directory when needed and refuses to use the same resolved
path for input and output.

## Cleaning Rules

The script recursively processes every string value while leaving dictionary
keys unchanged:

1. Normalize Unicode text to NFC.
2. Remove zero-width characters.
3. Trim leading and trailing whitespace.
4. Replace every consecutive whitespace sequence with one ASCII space.

The script preserves Chinese punctuation, capitalization, enum descriptions,
dates, numeric-looking strings, field names, list order, and the complete
nested structure. It does not convert values to English or split records into
JSONL.

## Validation

Before writing output, the script validates:

1. The input is valid UTF-8 JSON with no duplicate object keys.
2. The root is an object containing a non-empty `seed_cases` list.
3. Every seed case is an object with the required case fields.
4. Every claim card is an object with the required claim fields.
5. Every relation is an object with `from`, `to`, and `type`.
6. `case_id` values are unique.
7. `claim_id` values are unique within each case.
8. Every relation endpoint, `reference_pool` entry, and
   `minimal_solutions` entry references a claim in the same case.

Validation errors identify the offending JSON path and cause a non-zero exit.
The script does not infer or repair missing semantic data.

## Output and Failure Handling

The script writes UTF-8 JSON without a BOM, using two-space indentation, LF
line endings, and `ensure_ascii=False`.

The output is written to a temporary file in the destination directory and
atomically replaces the destination only after serialization succeeds. If
parsing, validation, or writing fails, the input remains untouched and no
partial destination file is left behind.

## Non-Goals

The script does not:

- modify the input file in place;
- translate, summarize, deduplicate, or reorder data;
- normalize enum descriptions to codes;
- generate embeddings or connect to Qdrant;
- add schema fields.

## Acceptance Criteria

- The script runs with the Python standard library only.
- A valid annotation file produces a complete nested JSON file with normalized
  string values and unchanged structure.
- Invalid JSON, duplicate keys, missing required fields, duplicate IDs, and
  broken references fail without producing partial output.
- Running the script twice on its cleaned output produces byte-identical JSON.
