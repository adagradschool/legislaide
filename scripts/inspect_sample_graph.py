#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


def load_outputs(artifacts_dir: Path) -> dict[str, dict]:
    outputs: dict[str, dict] = {}
    for path in sorted(artifacts_dir.glob("*.output.json")):
        data = json.loads(path.read_text())
        stem = path.stem.removesuffix(".output")
        outputs[stem] = data
    return outputs


def infer_node_id(stem: str) -> str:
    parts = stem.split("-", 1)
    return parts[1].upper().replace("-", "_") if len(parts) == 2 else stem.upper().replace("-", "_")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=Path("artifacts/codex_extraction_samples"),
    )
    args = parser.parse_args()

    outputs = load_outputs(args.artifacts_dir)
    section_nodes = {}
    term_nodes: dict[str, set[str]] = defaultdict(set)
    topic_nodes: dict[str, set[str]] = defaultdict(set)
    unresolved_refs = []
    edge_counts = Counter()
    section_roles = Counter()

    for stem, extraction in outputs.items():
        section_id = infer_node_id(stem)
        section_nodes[section_id] = extraction
        section_roles[extraction.get("section_role", "unknown")] += 1

        for item in extraction.get("defined_terms", []):
            term = item["term"].strip().lower()
            term_nodes[term].add(section_id)
            edge_counts["DEFINES"] += 1

        for topic in extraction.get("topics", []):
            topic_nodes[topic].add(section_id)
            edge_counts["HAS_TOPIC"] += 1

        for ref in extraction.get("cross_references", []):
            edge_counts["REFERENCES"] += 1
            if not ref.get("target_node_ids"):
                canonical = ref.get("target_canonical", {})
                unresolved_refs.append(
                    {
                        "source": section_id,
                        "target": ref.get("target_raw", ref.get("target")),
                        "target_kind": canonical.get("kind", ref.get("target_kind")),
                        "jurisdiction": canonical.get("jurisdiction"),
                        "relationship": ref.get("relationship"),
                    }
                )

    summary = {
        "section_count": len(section_nodes),
        "section_roles": dict(section_roles),
        "defined_term_count": len(term_nodes),
        "topic_count": len(topic_nodes),
        "edge_counts": dict(edge_counts),
        "shared_topics": {
            topic: sorted(sections)
            for topic, sections in topic_nodes.items()
            if len(sections) > 1
        },
        "defined_terms": {
            term: sorted(sections) for term, sections in sorted(term_nodes.items())
        },
        "unresolved_references": unresolved_refs,
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
