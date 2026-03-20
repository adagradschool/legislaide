#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any


RELATIONSHIP_TYPES = [
    "conflict",
    "potential_conflict",
    "consistent",
    "less_restrictive_local_rule",
    "more_restrictive_local_rule",
    "unclear",
    "irrelevant",
]

CONFIDENCE_TYPES = ["high", "medium", "low"]
RISK_TYPES = ["high", "medium", "low", "unclear"]
DEFAULT_CODEX_MODEL = "gpt-5.4"

ANALYSIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["provision_assessment", "section_assessments"],
    "properties": {
        "provision_assessment": {
            "type": "object",
            "additionalProperties": False,
            "required": ["overall_conflict_risk", "reason"],
            "properties": {
                "overall_conflict_risk": {"type": "string", "enum": RISK_TYPES},
                "reason": {"type": "string"},
            },
        },
        "section_assessments": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "section_id",
                    "relationship",
                    "confidence",
                    "reason",
                    "bill_evidence",
                    "local_evidence",
                ],
                "properties": {
                    "section_id": {"type": "string"},
                    "relationship": {"type": "string", "enum": RELATIONSHIP_TYPES},
                    "confidence": {"type": "string", "enum": CONFIDENCE_TYPES},
                    "reason": {"type": "string"},
                    "bill_evidence": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "local_evidence": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
            },
        },
    },
}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    records = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        records.append(json.loads(line))
    return records


def find_single_path(root: Path, base: Path, bill_query: str, filename: str) -> Path:
    bill_query = bill_query.lower()
    candidates = [
        path
        for path in (root / base).glob(f"*/{filename}")
        if bill_query in str(path.parent.name).lower() or bill_query in str(path).lower()
    ]
    if not candidates:
        raise SystemExit(f"no {filename} file matched {bill_query!r}")
    if len(candidates) > 1:
        names = ", ".join(str(path.relative_to(root)) for path in candidates[:5])
        raise SystemExit(f"multiple {filename} files matched {bill_query!r}: {names}")
    return candidates[0]


def run_leg_section_text(root: Path, graph: Path, section_id: str) -> dict[str, Any]:
    cmd = [
        "uv",
        "run",
        "--with-editable",
        ".",
        "leg",
        "graph",
        "section",
        "text",
        section_id,
        "--graph",
        str(graph),
        "--json",
    ]
    completed = subprocess.run(
        cmd,
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(completed.stdout)


def build_prompt(
    bill_id: str,
    provision_record: dict[str, Any],
    retrieval_record: dict[str, Any],
    candidate_sections: list[dict[str, Any]],
) -> str:
    provision = provision_record["provision"]
    payload = {
        "bill_id": bill_id,
        "chunk_id": provision_record["chunk_id"],
        "section_label": provision_record["section_label"],
        "bill_summary": provision.get("summary"),
        "provision_type": provision.get("provision_type"),
        "action_type": provision.get("action_type"),
        "target_code": provision.get("target_code"),
        "regulatory_subject": provision.get("regulatory_subject"),
        "regulatory_entity": provision.get("regulatory_entity"),
        "preemption_scope": provision.get("preemption_scope"),
        "thresholds": provision.get("thresholds"),
        "bill_text": provision_record["chunk_text"],
        "candidate_sections": candidate_sections,
    }
    return (
        "You are a careful legal analyst comparing one California state bill provision to a small set of municipal code sections.\n"
        "Return valid JSON only.\n"
        "Be conservative. Do not infer a conflict unless the local section text actually imposes, permits, or preserves something inconsistent with the bill provision.\n"
        "Use `less_restrictive_local_rule` when the local section is substantively more permissive than the bill, and the bill text appears to preserve that local flexibility.\n"
        "Use `more_restrictive_local_rule` when the local section is stricter than the bill but not clearly preempted by the provided bill text.\n"
        "Use `conflict` only when the bill and local rule cannot both operate as written.\n"
        "Use `potential_conflict` when the tension is real but depends on missing context or legal interpretation.\n"
        "Use `consistent` when the local section appears aligned with the bill.\n"
        "Use `irrelevant` when the section is not meaningfully related.\n"
        "For each assessed local section, cite short exact snippets from both the bill and the local section in `bill_evidence` and `local_evidence`.\n\n"
        "Input JSON:\n"
        f"{json.dumps(payload, indent=2)}\n"
    )


def run_codex_analysis(
    prompt: str,
    root: Path,
    model: str | None,
    artifacts_dir: Path,
    slug: str,
) -> tuple[dict[str, Any], str]:
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    schema_path = artifacts_dir / f"{slug}.schema.json"
    output_path = artifacts_dir / f"{slug}.output.json"
    stdout_path = artifacts_dir / f"{slug}.stdout.txt"
    schema_path.write_text(json.dumps(ANALYSIS_SCHEMA, indent=2))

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
        cwd=root,
        capture_output=True,
        text=True,
    )
    stdout_path.write_text(completed.stdout + ("\nSTDERR:\n" + completed.stderr if completed.stderr else ""))
    if completed.returncode != 0:
        raise RuntimeError(
            f"codex exec failed with code {completed.returncode}\n"
            f"stdout:\n{completed.stdout}\n\nstderr:\n{completed.stderr}"
        )
    return json.loads(output_path.read_text()), completed.stdout


def validate_analysis(data: dict[str, Any], expected_section_ids: set[str]) -> list[str]:
    errors: list[str] = []
    provision_assessment = data.get("provision_assessment", {})
    if provision_assessment.get("overall_conflict_risk") not in RISK_TYPES:
        errors.append("invalid overall_conflict_risk")
    if not provision_assessment.get("reason"):
        errors.append("missing provision-level reason")

    seen_section_ids: set[str] = set()
    for item in data.get("section_assessments", []):
        section_id = item.get("section_id")
        if section_id not in expected_section_ids:
            errors.append(f"unexpected section_id in output: {section_id!r}")
        if item.get("relationship") not in RELATIONSHIP_TYPES:
            errors.append(f"invalid relationship for {section_id!r}")
        if item.get("confidence") not in CONFIDENCE_TYPES:
            errors.append(f"invalid confidence for {section_id!r}")
        if not item.get("reason"):
            errors.append(f"missing reason for {section_id!r}")
        if not item.get("bill_evidence"):
            errors.append(f"missing bill_evidence for {section_id!r}")
        if not item.get("local_evidence"):
            errors.append(f"missing local_evidence for {section_id!r}")
        if section_id:
            seen_section_ids.add(section_id)

    missing = expected_section_ids - seen_section_ids
    for section_id in sorted(missing):
        errors.append(f"missing assessment for {section_id}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("bill", help="Bill id or artifact path fragment")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--graph",
        type=Path,
        default=Path("artifacts/sb543_local_cluster.graph.json"),
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
        help="Number of retrieved municipal sections to analyze per bill chunk",
    )
    parser.add_argument(
        "--chunk-ids",
        nargs="*",
        default=None,
        help="Optional subset of parsed chunk ids to analyze",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_CODEX_MODEL,
        help=f"Codex model to use (default: {DEFAULT_CODEX_MODEL})",
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=Path("artifacts/conflict_analysis"),
    )
    args = parser.parse_args()

    root = args.root.resolve()
    graph = (root / args.graph).resolve()
    provisions_path = find_single_path(root, Path("artifacts/bill_parsing"), args.bill, "provisions.jsonl")
    retrieval_path = find_single_path(root, Path("artifacts/retrieval"), args.bill, "retrieval.jsonl")

    provision_records = {record["chunk_id"]: record for record in load_jsonl(provisions_path)}
    retrieval_records = {record["chunk_id"]: record for record in load_jsonl(retrieval_path)}
    chunk_ids = [chunk_id for chunk_id in provision_records if chunk_id in retrieval_records]
    if args.chunk_ids:
        wanted = set(args.chunk_ids)
        chunk_ids = [chunk_id for chunk_id in chunk_ids if chunk_id in wanted]
    if not chunk_ids:
        raise SystemExit("no overlapping parsed provisions and retrieval records matched the requested filters")

    bill_id = next(iter(provision_records.values()))["bill_id"].lower()
    artifacts_dir = (root / args.artifacts_dir / bill_id).resolve()
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    results_path = artifacts_dir / "conflicts.jsonl"
    existing_results = {}
    if results_path.exists():
        existing_results = {record["chunk_id"]: record for record in load_jsonl(results_path)}

    summary: list[dict[str, Any]] = []
    for chunk_id in chunk_ids:
        provision_record = provision_records[chunk_id]
        retrieval_record = retrieval_records[chunk_id]
        candidate_sections = []
        expected_section_ids: set[str] = set()
        for candidate in retrieval_record.get("candidates", [])[: args.top_k]:
            section_id = candidate["section_id"]
            expected_section_ids.add(section_id)
            section_text = run_leg_section_text(root, graph, section_id)
            candidate_sections.append(
                {
                    "section_id": section_id,
                    "title": candidate.get("title"),
                    "subtitle": candidate.get("subtitle"),
                    "retrieval_score": candidate.get("score"),
                    "matched_terms": candidate.get("matched_terms"),
                    "path": section_text.get("path"),
                    "body": section_text.get("body"),
                }
            )

        slug = provision_record["chunk_id"].lower()
        prompt = build_prompt(provision_record["bill_id"], provision_record, retrieval_record, candidate_sections)
        analysis, stdout = run_codex_analysis(prompt, root, args.model, artifacts_dir, slug)
        validation_errors = validate_analysis(analysis, expected_section_ids)

        record = {
            "bill_id": provision_record["bill_id"],
            "chunk_id": chunk_id,
            "section_label": provision_record["section_label"],
            "top_k": args.top_k,
            "analysis": analysis,
            "validation_errors": validation_errors,
        }
        existing_results[chunk_id] = record
        summary.append(
            {
                "chunk_id": chunk_id,
                "section_label": provision_record["section_label"],
                "overall_conflict_risk": analysis["provision_assessment"]["overall_conflict_risk"],
                "validation_errors": validation_errors,
                "stdout_tail": stdout.strip().splitlines()[-3:],
            }
        )

    ordered_results = [
        existing_results[chunk_id]
        for chunk_id in provision_records
        if chunk_id in existing_results
    ]
    results_path.write_text("".join(json.dumps(record) + "\n" for record in ordered_results))

    print(json.dumps(summary, indent=2))
    print(f"\nDetailed results written to {results_path.relative_to(root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
