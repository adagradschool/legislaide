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


ACTION_TYPES = [
    "mandate",
    "prohibit",
    "permit",
    "tax",
    "exempt",
    "define",
    "procedural",
]

REFERENCE_TYPES = [
    "definitional",
    "procedural",
    "conditional",
    "exemptive",
]

SECTION_ROLES = [
    "operative",
    "definitions",
    "scope",
    "mixed",
]

REFERENCE_TARGET_KINDS = [
    "section",
    "container",
    "range",
    "internal",
    "external",
    "unknown",
]

REFERENCE_JURISDICTIONS = [
    "municipal",
    "state",
    "federal",
    "external",
    "unknown",
]

DEFAULT_CODEX_MODEL = "gpt-5.4"

SECTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "section_role",
        "section_role_reason",
        "defined_terms",
        "regulatory_actions",
        "topics",
        "cross_references",
        "savings_clause",
        "ordinance_history",
    ],
    "properties": {
        "section_role": {"type": "string", "enum": SECTION_ROLES},
        "section_role_reason": {"type": "string"},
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
        "regulatory_actions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "action_type",
                    "subject",
                    "entity",
                    "conditions",
                    "threshold",
                ],
                "properties": {
                    "action_type": {"type": "string", "enum": ACTION_TYPES},
                    "subject": {"type": "string"},
                    "entity": {"type": "string"},
                    "conditions": {"type": "string"},
                    "threshold": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["type", "value", "unit"],
                        "properties": {
                            "type": {
                                "anyOf": [
                                    {
                                        "type": "string",
                                        "enum": [
                                            "distance",
                                            "fee",
                                            "time",
                                            "size",
                                            "quantity",
                                            "height",
                                        ],
                                    },
                                    {"type": "null"},
                                ]
                            },
                            "value": {"anyOf": [{"type": "number"}, {"type": "null"}]},
                            "unit": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                        },
                    },
                },
            },
        },
        "topics": {
            "type": "array",
            "items": {"type": "string"},
        },
        "cross_references": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "target_raw",
                    "target_canonical",
                    "target_node_ids",
                    "relationship",
                    "context",
                ],
                "properties": {
                    "target_raw": {"type": "string"},
                    "target_canonical": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": [
                            "kind",
                            "chapter",
                            "article",
                            "division",
                            "section",
                            "range_start",
                            "range_end",
                            "jurisdiction",
                        ],
                        "properties": {
                            "kind": {
                                "type": "string",
                                "enum": REFERENCE_TARGET_KINDS,
                            },
                            "chapter": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                            "article": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                            "division": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                            "section": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                            "range_start": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                            "range_end": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                            "jurisdiction": {
                                "type": "string",
                                "enum": REFERENCE_JURISDICTIONS,
                            },
                        },
                    },
                    "target_node_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "relationship": {"type": "string", "enum": REFERENCE_TYPES},
                    "context": {"type": "string"},
                },
            },
        },
        "savings_clause": {
            "type": "object",
            "additionalProperties": False,
            "required": ["present", "text", "scope"],
            "properties": {
                "present": {"type": "boolean"},
                "text": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                "scope": {
                    "anyOf": [
                        {"type": "string", "enum": ["state", "federal", "both"]},
                        {"type": "null"},
                    ]
                },
            },
        },
        "ordinance_history": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["ordinance", "section_ref", "date"],
                "properties": {
                    "ordinance": {"type": "string"},
                    "section_ref": {"type": "string"},
                    "date": {"type": "string"},
                },
            },
        },
    },
}


@dataclass
class Document:
    path: Path
    metadata: dict[str, str]
    body: str

    @property
    def node_id(self) -> str:
        return self.metadata["node_id"]

    @property
    def node_type(self) -> str:
        return self.metadata.get("node_type", "")

    @property
    def title(self) -> str:
        return self.metadata.get("title", "")

    @property
    def subtitle(self) -> str:
        return self.metadata.get("subtitle", "")


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---\n"):
        raise ValueError("missing frontmatter")
    parts = text.split("\n---\n", 1)
    if len(parts) != 2:
        raise ValueError("unterminated frontmatter")
    raw_meta = parts[0][4:]
    body = parts[1].strip()
    meta: dict[str, str] = {}
    for line in raw_meta.splitlines():
        if not line.strip() or ":" not in line:
            continue
        key, value = line.split(":", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        meta[key.strip()] = value
    return meta, body


def load_documents(root: Path) -> dict[str, Document]:
    docs: dict[str, Document] = {}
    for path in sorted((root / "municipal_code_markdown").glob("*.md")):
        text = path.read_text()
        if not text.startswith("---\n"):
            continue
        meta, body = parse_frontmatter(text)
        node_id = meta.get("node_id")
        if not node_id:
            continue
        docs[node_id] = Document(path=path, metadata=meta, body=body)
    return docs


def normalize_section_number(value: str) -> str:
    value = value.strip()
    value = re.sub(r"^(SEC|Sec|Section)\.?\s*", "", value)
    value = re.sub(r"[)\],;:]$", "", value)
    return value.rstrip(".")


def build_resolution_index(docs: dict[str, Document]) -> dict[str, Any]:
    sections_by_number: dict[str, list[str]] = {}
    section_numbers_by_id: dict[str, str] = {}
    containers_by_label: dict[str, list[str]] = {}

    for node_id, doc in docs.items():
        if doc.node_type == "section":
            section_number = normalize_section_number(doc.title)
            if section_number:
                section_numbers_by_id[node_id] = section_number
                sections_by_number.setdefault(section_number, []).append(node_id)
        elif doc.node_type in {"chapter", "article", "division"}:
            title = doc.title.strip().rstrip(".")
            chapter_match = re.match(r"CHAPTER\s+(\d+)", title, re.I)
            if chapter_match:
                containers_by_label.setdefault(
                    f"chapter:{chapter_match.group(1)}", []
                ).append(node_id)
            division_match = re.match(r"DIVISION\s+(\d+)", title, re.I)
            if division_match:
                parts = node_id.split("_")
                chapter_num = None
                for part in parts:
                    ch_match = re.match(r"CH(\d+)", part, re.I)
                    if ch_match:
                        chapter_num = ch_match.group(1)
                        break
                if chapter_num:
                    containers_by_label.setdefault(
                        f"division:{division_match.group(1)}:chapter:{chapter_num}", []
                    ).append(node_id)

    return {
        "sections_by_number": sections_by_number,
        "section_numbers_by_id": section_numbers_by_id,
        "containers_by_label": containers_by_label,
    }


def parse_section_number_parts(value: str) -> tuple[int, ...] | None:
    if not re.fullmatch(r"\d+(?:\.\d+)+(?:-\d+)?", value):
        return None
    cleaned = value.replace("-", ".")
    try:
        return tuple(int(part) for part in cleaned.split("."))
    except ValueError:
        return None


def expand_section_range(
    start_number: str,
    end_number: str,
    section_numbers_by_id: dict[str, str],
) -> list[str]:
    start_parts = parse_section_number_parts(start_number)
    end_parts = parse_section_number_parts(end_number)
    if not start_parts or not end_parts or len(start_parts) != len(end_parts):
        return []
    if start_parts[:-1] != end_parts[:-1]:
        return []

    lower, upper = sorted([start_parts[-1], end_parts[-1]])
    resolved: list[str] = []
    for node_id, number in section_numbers_by_id.items():
        parts = parse_section_number_parts(number)
        if not parts or len(parts) != len(start_parts):
            continue
        if parts[:-1] != start_parts[:-1]:
            continue
        if lower <= parts[-1] <= upper:
            resolved.append(node_id)
    return resolved


def node_label(doc: Document) -> str:
    title = doc.metadata.get("title", "").strip()
    subtitle = doc.metadata.get("subtitle", "").strip()
    if subtitle:
        return f"{title} — {subtitle}"
    return title


def build_context(node_id: str, docs: dict[str, Document]) -> str:
    parts = node_id.split("_")
    labels: list[str] = []
    for idx in range(1, len(parts)):
        ancestor_id = "_".join(parts[:idx])
        doc = docs.get(ancestor_id)
        if not doc:
            continue
        if doc.node_type in {"other", ""}:
            continue
        labels.append(node_label(doc))
    return " > ".join(labels)


def find_ancestor_id(section_node_id: str, docs: dict[str, Document], target_type: str) -> str | None:
    parts = section_node_id.split("_")
    for idx in range(len(parts) - 1, 0, -1):
        ancestor_id = "_".join(parts[:idx])
        doc = docs.get(ancestor_id)
        if doc and doc.node_type == target_type:
            return ancestor_id
    return None


def load_section(root: Path, query: str, docs: dict[str, Document]) -> Document:
    query_lower = query.lower()
    exact = docs.get(query)
    if exact:
        return exact
    matches = [
        doc
        for doc in docs.values()
        if doc.node_type == "section"
        and (query_lower in doc.path.name.lower() or query_lower in doc.node_id.lower())
    ]
    if not matches:
        raise KeyError(f"no section matched {query!r}")
    if len(matches) > 1:
        names = ", ".join(match.path.name for match in matches[:5])
        raise KeyError(f"multiple sections matched {query!r}: {names}")
    return matches[0]


def build_prompt(section: Document, context: str) -> str:
    return (
        "You are a legal analyst extracting structured data from municipal code sections.\n"
        "Return valid JSON only. Do not include markdown fences or explanatory text.\n"
        "Be conservative. Do not invent resolved citations.\n"
        "If a threshold has no explicit numeric amount in the section text, set threshold.type, threshold.value, and threshold.unit to null.\n"
        "Never emit a non-null threshold.type with a null threshold.value.\n"
        "Use `section_role` to classify the section:\n"
        "- `operative`: direct legal requirements, prohibitions, permissions, procedures, thresholds\n"
        "- `definitions`: mostly defines terms\n"
        "- `scope`: introductory or umbrella section describing scope, applicability, or what following sections cover\n"
        "- `mixed`: substantial combination of the above\n"
        "Prefer `operative`, `definitions`, or `scope` when one clearly dominates. Use `mixed` only when the section genuinely combines definition-bank content and operative rules.\n"
        "For pure `definitions` or `scope` sections, `regulatory_actions` may be empty unless the section imposes a real operative rule.\n"
        "For cross references, preserve the citation exactly in `target_raw` and also emit a canonical citation object in `target_canonical`.\n"
        "Do not invent node ids. Leave `target_node_ids` empty unless the cited node id is literally obvious from the section text.\n"
        "Only include `cross_references` for substantive citations the section relies on. Do not treat ordinance-history notes or editor's notes as `cross_references`; those belong only in `ordinance_history`.\n"
        "If a definitions section says terms apply 'for the purposes of this division/article/chapter', include that internal scope reference in `cross_references`.\n"
        "Use `target_canonical.kind` for the citation shape and populate chapter/division/section/range fields when the citation text supports them.\n"
        "Use `jurisdiction` = `municipal` for city-code citations, `state` for state-law citations, `federal` for federal citations, `external` for other external materials, and `unknown` when unclear.\n\n"
        f"Context: {context}\n\n"
        f"Section ID: {section.node_id}\n"
        f"Section title: {section.metadata.get('title', '')}\n"
        f"Section subtitle: {section.metadata.get('subtitle', '')}\n\n"
        "Extract this schema exactly:\n"
        "{\n"
        '  "section_role": "operative|definitions|scope|mixed",\n'
        '  "section_role_reason": "one short sentence",\n'
        '  "defined_terms": [{"term": "...", "definition_summary": "..."}],\n'
        '  "regulatory_actions": [{"action_type": "mandate|prohibit|permit|tax|exempt|define|procedural", "subject": "what is regulated", "entity": "who is subject", "conditions": "when this applies", "threshold": {"type": "distance|fee|time|size|quantity|height|null", "value": null, "unit": null}}],\n'
        '  "topics": ["1-6 short free-form snake_case topical labels inferred from the section"],\n'
        '  "cross_references": [{"target_raw": "exact citation text", "target_canonical": {"kind": "section|container|range|internal|external|unknown", "chapter": "number or null", "article": "identifier or null", "division": "number or null", "section": "section number or null", "range_start": "section number or null", "range_end": "section number or null", "jurisdiction": "municipal|state|federal|external|unknown"}, "target_node_ids": ["best-effort node ids if literally obvious"], "relationship": "definitional|procedural|conditional|exemptive", "context": "why referenced"}],\n'
        '  "savings_clause": {"present": true/false, "text": "verbatim clause or null", "scope": "state|federal|both|null"},\n'
        '  "ordinance_history": [{"ordinance": "Ord. No. X", "section_ref": "exact section reference as written, or empty string if none is stated", "date": "M/D/YY"}]\n'
        "}\n\n"
        "Section text:\n"
        f"{section.body}\n"
    )


def unique_preserving_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return ordered


def resolve_cross_references(
    section: Document,
    extraction: dict[str, Any],
    resolution_index: dict[str, Any],
    docs: dict[str, Document],
) -> dict[str, Any]:
    sections_by_number = resolution_index["sections_by_number"]
    section_numbers_by_id = resolution_index["section_numbers_by_id"]
    containers_by_label = resolution_index["containers_by_label"]

    for ref in extraction.get("cross_references", []):
        existing_ids = list(ref.get("target_node_ids", []))
        target = ref.get("target_raw", ref.get("target", ""))
        canonical = ref.get("target_canonical", {})
        target_kind = canonical.get("kind", ref.get("target_kind"))
        target_lower = target.lower()

        resolved_ids: list[str] = []

        canonical_section = canonical.get("section")
        if canonical_section:
            resolved_ids.extend(sections_by_number.get(normalize_section_number(canonical_section), []))
        else:
            for match in re.finditer(r"(?:Sec(?:tion)?\.?)\s*(\d+(?:\.\d+)+(?:-\d+)?)", target, re.I):
                section_number = normalize_section_number(match.group(1))
                resolved_ids.extend(sections_by_number.get(section_number, []))

        canonical_chapter = canonical.get("chapter")
        canonical_division = canonical.get("division")
        chapter_match = re.search(r"chapter\s+(\d+)", target, re.I)
        division_match = re.search(r"division\s+(\d+)", target, re.I)
        chapter_number = canonical_chapter or (chapter_match.group(1) if chapter_match else None)
        division_number = canonical_division or (division_match.group(1) if division_match else None)
        if target_kind == "container" and chapter_number and division_number:
            matches = containers_by_label.get(
                f"division:{division_number}:chapter:{chapter_number}",
                [],
            )
            if len(matches) == 1:
                resolved_ids.extend(matches)
        elif target_kind == "container" and chapter_number:
            resolved_ids.extend(
                containers_by_label.get(f"chapter:{chapter_number}", [])
            )

        if target_kind == "range":
            numbers = []
            if canonical.get("range_start"):
                numbers.append(normalize_section_number(canonical["range_start"]))
            if canonical.get("range_end"):
                numbers.append(normalize_section_number(canonical["range_end"]))
            if not numbers:
                numbers = [
                    normalize_section_number(value)
                    for value in re.findall(r"(?:Sec(?:tion)?\.?)\s*(\d+(?:\.\d+)+(?:-\d+)?)", target, re.I)
                ]
            for number in numbers:
                resolved_ids.extend(sections_by_number.get(number, []))
            if len(numbers) >= 2:
                resolved_ids.extend(
                    expand_section_range(numbers[0], numbers[1], section_numbers_by_id)
                )

        if not resolved_ids and target_lower.startswith("sec. "):
            number = normalize_section_number(target)
            resolved_ids.extend(sections_by_number.get(number, []))

        if target_kind == "internal":
            if "this division" in target_lower:
                ancestor_id = find_ancestor_id(section.node_id, docs, "division")
                if ancestor_id:
                    resolved_ids.append(ancestor_id)
            elif "this article" in target_lower:
                ancestor_id = find_ancestor_id(section.node_id, docs, "article")
                if ancestor_id:
                    resolved_ids.append(ancestor_id)
            elif "this chapter" in target_lower:
                ancestor_id = find_ancestor_id(section.node_id, docs, "chapter")
                if ancestor_id:
                    resolved_ids.append(ancestor_id)
            elif "this section" in target_lower:
                resolved_ids.append(section.node_id)

        if resolved_ids:
            ref["target_node_ids"] = unique_preserving_order(resolved_ids)
        elif target_kind in {"section", "container", "range"}:
            ref["target_node_ids"] = []
        else:
            ref["target_node_ids"] = unique_preserving_order(existing_ids)

    return extraction


def validate_extraction(section: Document, extraction: dict[str, Any], all_node_ids: set[str]) -> list[str]:
    errors: list[str] = []
    if extraction.get("section_role") not in SECTION_ROLES:
        errors.append(f"invalid section_role: {extraction.get('section_role')}")
    if not extraction.get("section_role_reason"):
        errors.append("missing section_role_reason")
    for action in extraction.get("regulatory_actions", []):
        if action.get("action_type") not in ACTION_TYPES:
            errors.append(f"invalid action_type: {action.get('action_type')}")
        threshold = action.get("threshold", {})
        threshold_type = threshold.get("type")
        threshold_value = threshold.get("value")
        threshold_unit = threshold.get("unit")
        if threshold_type is None and (threshold_value is not None or threshold_unit is not None):
            errors.append("threshold has value/unit without a threshold type")
        if threshold_type is not None and threshold_value is None:
            errors.append(f"threshold type {threshold_type!r} is missing a numeric value")
    for topic in extraction.get("topics", []):
        if not isinstance(topic, str) or not topic.strip():
            errors.append(f"invalid topic: {topic!r}")
    for ref in extraction.get("cross_references", []):
        canonical = ref.get("target_canonical", {})
        for target_node_id in ref.get("target_node_ids", []):
            if target_node_id not in all_node_ids:
                errors.append(f"unresolved cross-reference: {target_node_id}")
        if ref.get("relationship") not in REFERENCE_TYPES:
            errors.append(f"invalid reference relationship: {ref.get('relationship')}")
        if canonical.get("kind") not in REFERENCE_TARGET_KINDS:
            errors.append(f"invalid target kind: {canonical.get('kind')}")
        if canonical.get("jurisdiction") not in REFERENCE_JURISDICTIONS:
            errors.append(f"invalid target jurisdiction: {canonical.get('jurisdiction')}")
    savings_clause = extraction.get("savings_clause", {})
    if savings_clause.get("present") and not savings_clause.get("text"):
        errors.append("savings clause present without text")
    ordinance_note_match = re.search(r"\((Ord\..*)\)\s*$", section.body, re.MULTILINE)
    ordinance_note = ordinance_note_match.group(1) if ordinance_note_match else ""
    for item in extraction.get("ordinance_history", []):
        if not item.get("ordinance") or not item.get("date"):
            errors.append("incomplete ordinance history entry")
        section_ref = item.get("section_ref", "")
        if section_ref and "§" not in ordinance_note:
            errors.append(f"ordinance history includes section_ref {section_ref!r} not present in raw note")
    raw_refs = re.findall(r"Chapter\s+\d+|Section\s+[\d\.-]+", section.body)
    if raw_refs and not extraction.get("cross_references"):
        errors.append(
            f"raw text contains {len(raw_refs)} apparent citations but extraction has no cross references"
        )
    if extraction.get("section_role") == "definitions" and not extraction.get("defined_terms"):
        errors.append("definitions section has no defined_terms")
    return errors


def run_codex(prompt: str, workdir: Path, model: str | None, artifacts_dir: Path, slug: str) -> tuple[dict[str, Any], str]:
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    schema_path = artifacts_dir / f"{slug}.schema.json"
    output_path = artifacts_dir / f"{slug}.output.json"
    stdout_path = artifacts_dir / f"{slug}.stdout.txt"
    schema_path.write_text(json.dumps(SECTION_SCHEMA, indent=2))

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


def sanitize_slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "sections",
        nargs="*",
        default=[
            "s21-82",
            "s8-18-05",
            "s46-2-2-25",
        ],
        help="Section node_id or filename fragment",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="Repository root",
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=Path("artifacts/codex_extraction_samples"),
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_CODEX_MODEL,
        help=f"Codex model to use (default: {DEFAULT_CODEX_MODEL})",
    )
    args = parser.parse_args()

    root = args.root.resolve()
    artifacts_dir = (root / args.artifacts_dir).resolve()
    docs = load_documents(root)
    all_node_ids = set(docs)
    resolution_index = build_resolution_index(docs)
    results_path = artifacts_dir / "results.jsonl"
    summary: list[dict[str, Any]] = []

    if results_path.exists():
        results_path.unlink()

    for query in args.sections:
        section = load_section(root, query, docs)
        context = build_context(section.node_id, docs)
        prompt = build_prompt(section, context)
        slug = sanitize_slug(section.path.stem)
        extraction, stdout = run_codex(prompt, root, args.model, artifacts_dir, slug)
        extraction = resolve_cross_references(section, extraction, resolution_index, docs)
        (artifacts_dir / f"{slug}.output.json").write_text(json.dumps(extraction))
        errors = validate_extraction(section, extraction, all_node_ids)
        record = {
            "query": query,
            "path": str(section.path.relative_to(root)),
            "node_id": section.node_id,
            "context": context,
            "extraction": extraction,
            "validation_errors": errors,
        }
        with results_path.open("a") as handle:
            handle.write(json.dumps(record) + "\n")
        summary.append(
            {
                "node_id": section.node_id,
                "path": str(section.path.relative_to(root)),
                "section_role": extraction.get("section_role"),
                "topics": extraction.get("topics", []),
                "regulatory_actions": len(extraction.get("regulatory_actions", [])),
                "cross_references": len(extraction.get("cross_references", [])),
                "validation_errors": errors,
                "stdout_tail": stdout.strip().splitlines()[-3:],
            }
        )

    print(json.dumps(summary, indent=2))
    print(f"\nDetailed results written to {results_path.relative_to(root)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
