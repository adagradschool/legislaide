#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


PROVISION_TYPES = [
    "finding",
    "definition",
    "operative",
    "applicability",
    "preemption",
    "severability",
    "effective_date",
    "other",
]

ACTION_TYPES = [
    "mandate",
    "prohibit",
    "permit",
    "preempt",
    "define",
    "amend",
    "repeal",
    None,
]

THRESHOLD_TYPES = [
    "distance",
    "fee",
    "time",
    "size",
    "quantity",
    "height",
    "percentage",
    "date",
    None,
]

DEFAULT_CODEX_MODEL = "gpt-5.4"

PROVISION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "provision_type",
        "action_type",
        "target_code",
        "regulatory_subject",
        "regulatory_entity",
        "defined_terms",
        "preemption_scope",
        "local_regulation_references",
        "thresholds",
        "summary",
    ],
    "properties": {
        "provision_type": {"type": "string", "enum": PROVISION_TYPES},
        "action_type": {"anyOf": [{"type": "string", "enum": [x for x in ACTION_TYPES if x is not None]}, {"type": "null"}]},
        "target_code": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "regulatory_subject": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "regulatory_entity": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "defined_terms": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["term", "definition_summary"],
                "properties": {
                    "term": {"type": "string"},
                    "definition_summary": {"type": "string"},
                },
            },
        },
        "preemption_scope": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "applies_to_charter_cities",
                "declared_statewide_concern",
                "allows_stricter_local_laws",
                "allows_less_restrictive_local_laws",
                "preemption_text",
            ],
            "properties": {
                "applies_to_charter_cities": {"type": "boolean"},
                "declared_statewide_concern": {"type": "boolean"},
                "allows_stricter_local_laws": {"type": "boolean"},
                "allows_less_restrictive_local_laws": {"type": "boolean"},
                "preemption_text": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            },
        },
        "local_regulation_references": {
            "type": "array",
            "items": {"type": "string"},
        },
        "thresholds": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["type", "value", "unit", "description"],
                "properties": {
                    "type": {"anyOf": [{"type": "string", "enum": [x for x in THRESHOLD_TYPES if x is not None]}, {"type": "null"}]},
                    "value": {"anyOf": [{"type": "number"}, {"type": "null"}]},
                    "unit": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                    "description": {"type": "string"},
                },
            },
        },
        "summary": {"type": "string"},
    },
}


@dataclass
class BillChunk:
    bill_id: str
    chunk_id: str
    section_label: str
    body: str


def parse_bill_id(text: str, path: Path) -> str:
    heading = text.splitlines()[0].strip() if text.strip() else ""
    match = re.match(r"#\s+([A-Z]{1,3}-?\d+[A-Z]?)\b", heading)
    if match:
        return match.group(1).replace("-", "").upper()
    return path.stem.upper()


def sanitize_slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("_")


def chunk_bill_text(text: str, bill_id: str) -> list[BillChunk]:
    marker = "\nBill Text\n"
    if marker not in text:
        raise ValueError("bill markdown does not contain a Bill Text section")
    operative_text = text.split(marker, 1)[1].strip()
    pattern = re.compile(r"^(SECTION \d+\.|SEC\. \d+\.)\s*$", re.M)
    matches = list(pattern.finditer(operative_text))
    if not matches:
        raise ValueError("no SECTION/SEC chunk markers found in bill text")

    chunks: list[BillChunk] = []
    for idx, match in enumerate(matches):
        start = match.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(operative_text)
        chunk_text = operative_text[start:end].strip()
        section_label = match.group(1).strip()
        chunk_id = f"{bill_id}_{sanitize_slug(section_label.lower().replace('.', ''))}"
        chunks.append(
            BillChunk(
                bill_id=bill_id,
                chunk_id=chunk_id,
                section_label=section_label,
                body=chunk_text,
            )
        )
    return chunks


def build_prompt(bill_title: str, chunk: BillChunk) -> str:
    return (
        "You are a legal analyst parsing a California state bill into structured provisions.\n"
        "Return valid JSON only. Be conservative and do not invent obligations or preemption effects.\n"
        "Classify the chunk by its legal role in the bill. A chunk may be mostly definitions, mostly operative, or mostly preemption/applicability.\n"
        "Use `provision_type = finding` for legislative findings or intent, `definition` when the chunk primarily defines terms, "
        "`operative` for direct legal requirements, `applicability` for scope/application statements, `preemption` for local-override rules, "
        "`effective_date` for timing/boilerplate timing, `severability` for severability, and `other` otherwise.\n"
        "Use `action_type = preempt` only when the chunk overrides or supersedes local law or authority.\n"
        "For `preemption_scope`, mark booleans only when the text clearly supports them. Otherwise use false.\n"
        "For thresholds, only include values that are explicit in the text.\n\n"
        f"Bill: {bill_title}\n"
        f"Chunk label: {chunk.section_label}\n"
        f"Chunk id: {chunk.chunk_id}\n\n"
        "Return this schema exactly:\n"
        "{\n"
        '  "provision_type": "finding|definition|operative|applicability|preemption|severability|effective_date|other",\n'
        '  "action_type": "mandate|prohibit|permit|preempt|define|amend|repeal|null",\n'
        '  "target_code": "Government Code Section ... or null",\n'
        '  "regulatory_subject": "short description or null",\n'
        '  "regulatory_entity": "short description or null",\n'
        '  "defined_terms": [{"term": "...", "definition_summary": "..."}],\n'
        '  "preemption_scope": {"applies_to_charter_cities": true/false, "declared_statewide_concern": true/false, "allows_stricter_local_laws": true/false, "allows_less_restrictive_local_laws": true/false, "preemption_text": "verbatim text or null"},\n'
        '  "local_regulation_references": ["verbatim snippets about local ordinances, local agencies, local authority, or conflicting local law"],\n'
        '  "thresholds": [{"type": "distance|fee|time|size|quantity|height|percentage|date|null", "value": null, "unit": null, "description": "what the threshold limits"}],\n'
        '  "summary": "one concise sentence"\n'
        "}\n\n"
        "Chunk text:\n"
        f"{chunk.body}\n"
    )


def run_codex(prompt: str, workdir: Path, model: str | None, artifacts_dir: Path, slug: str) -> tuple[dict[str, Any], str]:
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    schema_path = artifacts_dir / f"{slug}.schema.json"
    output_path = artifacts_dir / f"{slug}.output.json"
    stdout_path = artifacts_dir / f"{slug}.stdout.txt"
    schema_path.write_text(json.dumps(PROVISION_SCHEMA, indent=2))

    cmd = [
        "codex",
        "exec",
        "--skip-git-repo-check",
        "-o",
        str(output_path),
        "--output-schema",
        str(schema_path),
    ]
    if model:
        cmd.extend(["--model", model])
    cmd.append(prompt)

    completed = subprocess.run(
        cmd,
        cwd=workdir,
        capture_output=True,
        text=True,
    )
    stdout_path.write_text(completed.stdout + ("\nSTDERR:\n" + completed.stderr if completed.stderr else ""))
    if completed.returncode != 0:
        raise RuntimeError(
            f"codex exec failed with code {completed.returncode}\n"
            f"stdout:\n{completed.stdout}\n\nstderr:\n{completed.stderr}"
        )
    raw_output = output_path.read_text().strip()
    return json.loads(raw_output), completed.stdout


def validate_provision(data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if data.get("provision_type") not in PROVISION_TYPES:
        errors.append(f"invalid provision_type: {data.get('provision_type')!r}")
    if data.get("action_type") not in ACTION_TYPES:
        errors.append(f"invalid action_type: {data.get('action_type')!r}")
    for item in data.get("defined_terms", []):
        if not item.get("term") or not item.get("definition_summary"):
            errors.append("defined term missing term or definition_summary")
    for item in data.get("thresholds", []):
        threshold_type = item.get("type")
        if threshold_type not in THRESHOLD_TYPES:
            errors.append(f"invalid threshold type: {threshold_type!r}")
        if threshold_type is None and item.get("value") is not None:
            errors.append("threshold has numeric value without type")
    if not data.get("summary"):
        errors.append("missing summary")
    return errors


def load_existing_jsonl(path: Path, key_field: str) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    records: dict[str, dict[str, Any]] = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        key = item.get(key_field)
        if key:
            records[key] = item
    return records


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "bill",
        help="Bill markdown file path or filename fragment",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=Path("artifacts/bill_parsing"),
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_CODEX_MODEL,
        help=f"Codex model to use (default: {DEFAULT_CODEX_MODEL})",
    )
    parser.add_argument(
        "--sections",
        nargs="*",
        default=None,
        help="Optional subset of section labels to parse, e.g. 'SEC. 3.' 'SEC. 7.'",
    )
    args = parser.parse_args()

    root = args.root.resolve()
    bill_query = args.bill.lower()
    bill_paths = [
        path
        for path in (root / "bills" / "markdown").glob("*.md")
        if bill_query in path.name.lower() or bill_query in path.stem.lower()
    ]
    if not bill_paths:
        raise SystemExit(f"no bill matched {args.bill!r}")
    if len(bill_paths) > 1:
        names = ", ".join(path.name for path in bill_paths[:5])
        raise SystemExit(f"multiple bills matched {args.bill!r}: {names}")

    bill_path = bill_paths[0]
    text = bill_path.read_text()
    bill_id = parse_bill_id(text, bill_path)
    bill_title = text.splitlines()[0].removeprefix("# ").strip()
    chunks = chunk_bill_text(text, bill_id)

    selected_labels = {label.strip() for label in args.sections} if args.sections else None
    if selected_labels:
        chunks = [chunk for chunk in chunks if chunk.section_label in selected_labels]
        if not chunks:
            raise SystemExit("no bill chunks matched --sections filter")

    artifacts_dir = (root / args.artifacts_dir / bill_id.lower()).resolve()
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    (artifacts_dir / "chunks.json").write_text(
        json.dumps(
            [
                {
                    "bill_id": chunk.bill_id,
                    "chunk_id": chunk.chunk_id,
                    "section_label": chunk.section_label,
                    "body": chunk.body,
                }
                for chunk in chunks
            ],
            indent=2,
        )
    )

    results_path = artifacts_dir / "provisions.jsonl"
    existing_records = load_existing_jsonl(results_path, "chunk_id")

    summary: list[dict[str, Any]] = []
    for chunk in chunks:
        slug = sanitize_slug(chunk.chunk_id.lower())
        prompt = build_prompt(bill_title, chunk)
        provision, stdout = run_codex(prompt, root, args.model, artifacts_dir, slug)
        errors = validate_provision(provision)
        record = {
            "bill_id": bill_id,
            "bill_path": str(bill_path.relative_to(root)),
            "chunk_id": chunk.chunk_id,
            "section_label": chunk.section_label,
            "chunk_text": chunk.body,
            "provision": provision,
            "validation_errors": errors,
        }
        existing_records[chunk.chunk_id] = record
        summary.append(
            {
                "chunk_id": chunk.chunk_id,
                "section_label": chunk.section_label,
                "provision_type": provision.get("provision_type"),
                "action_type": provision.get("action_type"),
                "target_code": provision.get("target_code"),
                "defined_terms": len(provision.get("defined_terms", [])),
                "local_regulation_references": len(provision.get("local_regulation_references", [])),
                "thresholds": len(provision.get("thresholds", [])),
                "validation_errors": errors,
                "stdout_tail": stdout.strip().splitlines()[-3:],
            }
        )

    ordered_records = [
        existing_records[chunk.chunk_id]
        for chunk in chunk_bill_text(text, bill_id)
        if chunk.chunk_id in existing_records
    ]
    results_path.write_text("".join(json.dumps(record) + "\n" for record in ordered_records))

    print(json.dumps(summary, indent=2))
    print(f"\nDetailed results written to {results_path.relative_to(root)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
