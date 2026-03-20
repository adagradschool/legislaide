#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from run_codex_section_extraction import Document, load_documents


CONTAINER_TYPES = {"part", "chapter", "article", "division"}


def slugify(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9]+", "_", value)
    return value.strip("_") or "unknown"


def infer_output_path(artifacts_dir: Path, doc: Document) -> Path:
    return artifacts_dir / f"{doc.path.stem}.output.json"


def load_cluster_section_paths(root: Path, cluster_file: Path) -> list[Path]:
    text = cluster_file.read_text()
    paths: list[Path] = []
    seen: set[Path] = set()
    for match in re.finditer(r"`(municipal_code_markdown/[^`]+\.md)`", text):
        rel_path = Path(match.group(1))
        abs_path = (root / rel_path).resolve()
        if abs_path in seen:
            continue
        seen.add(abs_path)
        paths.append(abs_path)
    return paths


def load_extractions(artifacts_dir: Path) -> dict[str, dict[str, Any]]:
    extractions: dict[str, dict[str, Any]] = {}
    for path in artifacts_dir.glob("*.output.json"):
        try:
            data = json.loads(path.read_text())
        except json.JSONDecodeError:
            continue
        extractions[path.stem.removesuffix(".output")] = data
    return extractions


def extraction_artifact_status(artifacts_dir: Path, doc: Document) -> str:
    stem = doc.path.stem
    output_path = artifacts_dir / f"{stem}.output.json"
    schema_path = artifacts_dir / f"{stem}.schema.json"
    stdout_path = artifacts_dir / f"{stem}.stdout.txt"
    if output_path.exists():
        return "completed"
    if schema_path.exists() or stdout_path.exists():
        return "started_without_output"
    return "not_started"


def latest_ordinance_date(extraction: dict[str, Any] | None) -> str | None:
    if not extraction:
        return None
    history = extraction.get("ordinance_history", [])
    if not history:
        return None
    return history[-1].get("date")


def canonical_ref_string(ref: dict[str, Any]) -> str:
    canonical = ref.get("target_canonical", {})
    if not canonical:
        return ""
    return json.dumps(canonical, sort_keys=True)


def add_ancestors(node_id: str, docs: dict[str, Document], included: dict[str, str], reason: str) -> None:
    parts = node_id.split("_")
    for idx in range(1, len(parts)):
        ancestor_id = "_".join(parts[:idx])
        doc = docs.get(ancestor_id)
        if not doc:
            continue
        if ancestor_id not in included:
            included[ancestor_id] = reason


def add_node_if_present(node_id: str, docs: dict[str, Document], included: dict[str, str], reason: str) -> None:
    if node_id not in docs:
        return
    if node_id not in included:
        included[node_id] = reason
    add_ancestors(node_id, docs, included, "ancestor")


def build_term_mentions_pattern(term: str) -> re.Pattern[str]:
    escaped = re.escape(term)
    return re.compile(rf"(?<!\w){escaped}(?!\w)", re.I)


def stringify_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, str)):
        return str(value)
    return json.dumps(value, sort_keys=True)


def compute_term_similarity_edges(
    term_nodes: dict[str, dict[str, Any]],
    threshold: float,
    model_name: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        return [], {
            "enabled": False,
            "model": model_name,
            "threshold": threshold,
            "error": f"sentence-transformers unavailable: {exc}",
        }

    term_ids = sorted(term_nodes)
    if len(term_ids) < 2:
        return [], {
            "enabled": True,
            "model": model_name,
            "threshold": threshold,
            "pair_count": 0,
        }

    texts = []
    for term_id in term_ids:
        attrs = term_nodes[term_id]
        texts.append(f"{attrs['term']}: {attrs.get('definition_summary', '')}")

    model = SentenceTransformer(model_name)
    embeddings = model.encode(texts, normalize_embeddings=True)
    similarity_matrix = embeddings @ embeddings.T

    edges: list[dict[str, Any]] = []
    for idx, source_id in enumerate(term_ids):
        for jdx in range(idx + 1, len(term_ids)):
            score = float(similarity_matrix[idx][jdx])
            if score < threshold:
                continue
            edges.append(
                {
                    "source": source_id,
                    "target": term_ids[jdx],
                    "attrs": {
                        "type": "SIMILAR_TO",
                        "weight": round(score, 6),
                        "similarity_model": model_name,
                    },
                }
            )

    return edges, {
        "enabled": True,
        "model": model_name,
        "threshold": threshold,
        "pair_count": len(edges),
    }


def write_graphml(path: Path, nodes: dict[str, dict[str, Any]], edges: list[dict[str, Any]]) -> None:
    node_keys = sorted({key for attrs in nodes.values() for key in attrs})
    edge_keys = sorted({key for edge in edges for key in edge["attrs"]})

    graphml = ET.Element(
        "graphml",
        {
            "xmlns": "http://graphml.graphdrawing.org/xmlns",
            "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
            "xsi:schemaLocation": (
                "http://graphml.graphdrawing.org/xmlns "
                "http://graphml.graphdrawing.org/xmlns/1.0/graphml.xsd"
            ),
        },
    )
    for key in node_keys:
        ET.SubElement(
            graphml,
            "key",
            {
                "id": f"node_{key}",
                "for": "node",
                "attr.name": key,
                "attr.type": "string",
            },
        )
    for key in edge_keys:
        ET.SubElement(
            graphml,
            "key",
            {
                "id": f"edge_{key}",
                "for": "edge",
                "attr.name": key,
                "attr.type": "string",
            },
        )

    graph = ET.SubElement(graphml, "graph", {"id": "G", "edgedefault": "directed"})
    for node_id, attrs in sorted(nodes.items()):
        node_el = ET.SubElement(graph, "node", {"id": node_id})
        for key, value in sorted(attrs.items()):
            data_el = ET.SubElement(node_el, "data", {"key": f"node_{key}"})
            data_el.text = stringify_value(value)

    for idx, edge in enumerate(edges):
        edge_el = ET.SubElement(
            graph,
            "edge",
            {
                "id": f"e{idx}",
                "source": edge["source"],
                "target": edge["target"],
            },
        )
        for key, value in sorted(edge["attrs"].items()):
            data_el = ET.SubElement(edge_el, "data", {"key": f"edge_{key}"})
            data_el.text = stringify_value(value)

    ET.ElementTree(graphml).write(path, encoding="utf-8", xml_declaration=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
    )
    parser.add_argument(
        "--cluster-file",
        type=Path,
        default=Path("artifacts/sb543_relevant_clusters.md"),
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=Path("artifacts/codex_extraction_samples"),
    )
    parser.add_argument(
        "--graphml-out",
        type=Path,
        default=Path("artifacts/sb543_local_cluster.graphml"),
    )
    parser.add_argument(
        "--summary-out",
        type=Path,
        default=Path("artifacts/sb543_local_cluster.summary.json"),
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=Path("artifacts/sb543_local_cluster.graph.json"),
    )
    parser.add_argument(
        "--similarity-threshold",
        type=float,
        default=0.5,
    )
    parser.add_argument(
        "--similarity-model",
        default="all-MiniLM-L6-v2",
    )
    args = parser.parse_args()

    root = args.root.resolve()
    cluster_file = (root / args.cluster_file).resolve()
    artifacts_dir = (root / args.artifacts_dir).resolve()
    docs = load_documents(root)
    extractions = load_extractions(artifacts_dir)

    seed_paths = load_cluster_section_paths(root, cluster_file)
    seed_docs: list[Document] = []
    included_reason: dict[str, str] = {}
    missing_seed_paths: list[str] = []

    for path in seed_paths:
        try:
            rel_path = path.relative_to(root)
        except ValueError:
            rel_path = path
        text = path.read_text()
        if not text.startswith("---\n"):
            missing_seed_paths.append(str(rel_path))
            continue
        meta = {}
        for line in text.split("\n---\n", 1)[0][4:].splitlines():
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] == '"':
                value = value[1:-1]
            meta[key.strip()] = value
        node_id = meta.get("node_id")
        if not node_id or node_id not in docs:
            missing_seed_paths.append(str(rel_path))
            continue
        seed_doc = docs[node_id]
        seed_docs.append(seed_doc)
        included_reason[node_id] = "seed"
        add_ancestors(node_id, docs, included_reason, "ancestor")

    for seed_doc in seed_docs:
        extraction = extractions.get(seed_doc.path.stem)
        if not extraction:
            continue
        for ref in extraction.get("cross_references", []):
            for target_id in ref.get("target_node_ids", []):
                add_node_if_present(target_id, docs, included_reason, "reference_expansion")

    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    edge_keys: set[tuple[str, str, str, str]] = set()
    term_nodes: dict[str, str] = {}
    term_patterns: dict[str, re.Pattern[str]] = {}
    term_node_attrs: dict[str, dict[str, Any]] = {}

    def add_edge(source: str, target: str, edge_type: str, **attrs: Any) -> None:
        key = (source, target, edge_type, json.dumps(attrs, sort_keys=True, default=str))
        if key in edge_keys:
            return
        edge_keys.add(key)
        edges.append({"source": source, "target": target, "attrs": {"type": edge_type, **attrs}})

    for node_id, reason in sorted(included_reason.items()):
        doc = docs[node_id]
        extraction = extractions.get(doc.path.stem) if doc.node_type == "section" else None
        node_kind = "Container" if doc.node_type in CONTAINER_TYPES else "Section" if doc.node_type == "section" else doc.node_type.title()
        nodes[node_id] = {
            "node_type": node_kind,
            "source_reason": reason,
            "municode_node_type": doc.node_type,
            "title": doc.title,
            "subtitle": doc.subtitle,
            "path": str(doc.path.relative_to(root)),
            "url": doc.metadata.get("url", ""),
        }
        if doc.node_type in CONTAINER_TYPES:
            nodes[node_id]["level"] = doc.node_type
        if extraction:
            nodes[node_id]["section_role"] = extraction.get("section_role", "")
            nodes[node_id]["topics_count"] = len(extraction.get("topics", []))
            nodes[node_id]["defined_terms_count"] = len(extraction.get("defined_terms", []))
            nodes[node_id]["regulatory_actions_count"] = len(extraction.get("regulatory_actions", []))
            nodes[node_id]["has_savings_clause"] = extraction.get("savings_clause", {}).get("present", False)
            nodes[node_id]["ordinance_date"] = latest_ordinance_date(extraction) or ""
            nodes[node_id]["topics_json"] = extraction.get("topics", [])
            nodes[node_id]["regulatory_actions_json"] = extraction.get("regulatory_actions", [])
            nodes[node_id]["cross_references_json"] = extraction.get("cross_references", [])
            nodes[node_id]["ordinance_history_json"] = extraction.get("ordinance_history", [])

        parent_id = "_".join(node_id.split("_")[:-1])
        if parent_id and parent_id in included_reason:
            add_edge(parent_id, node_id, "CONTAINS")

    for node_id, reason in sorted(included_reason.items()):
        doc = docs[node_id]
        if doc.node_type != "section":
            continue
        extraction = extractions.get(doc.path.stem)
        if not extraction:
            continue

        for item in extraction.get("defined_terms", []):
            term = item["term"].strip()
            normalized_term = term.lower()
            term_node_id = term_nodes.get(normalized_term)
            if not term_node_id:
                term_node_id = f"TERM_{slugify(normalized_term)}"
                term_nodes[normalized_term] = term_node_id
                term_patterns[normalized_term] = build_term_mentions_pattern(term)
                nodes[term_node_id] = {
                    "node_type": "DefinedTerm",
                    "term": term,
                    "definition_summary": item.get("definition_summary", ""),
                }
                term_node_attrs[term_node_id] = nodes[term_node_id]
            add_edge(
                node_id,
                term_node_id,
                "DEFINES",
                definition_summary=item.get("definition_summary", ""),
            )

        for ref in extraction.get("cross_references", []):
            for target_id in ref.get("target_node_ids", []):
                if target_id not in nodes:
                    continue
                add_edge(
                    node_id,
                    target_id,
                    "REFERENCES",
                    reference_type=ref.get("relationship", ""),
                    reference_text=ref.get("target_raw", ""),
                    target_canonical=canonical_ref_string(ref),
                    context=ref.get("context", ""),
                )

    for node_id, reason in sorted(included_reason.items()):
        doc = docs[node_id]
        if doc.node_type != "section":
            continue
        extraction = extractions.get(doc.path.stem)
        defined_here = {item["term"].strip().lower() for item in extraction.get("defined_terms", [])} if extraction else set()
        body = doc.body
        for normalized_term, term_node_id in term_nodes.items():
            if normalized_term in defined_here:
                continue
            if term_patterns[normalized_term].search(body):
                add_edge(node_id, term_node_id, "USES_TERM")

    similarity_edges, similarity_summary = compute_term_similarity_edges(
        term_node_attrs,
        args.similarity_threshold,
        args.similarity_model,
    )
    for edge in similarity_edges:
        add_edge(edge["source"], edge["target"], edge["attrs"].pop("type"), **edge["attrs"])

    graph_data = {
        "nodes": [{"id": node_id, **attrs} for node_id, attrs in sorted(nodes.items())],
        "edges": [
            {"source": edge["source"], "target": edge["target"], **edge["attrs"]}
            for edge in edges
        ],
    }

    edge_counts = Counter(edge["attrs"]["type"] for edge in edges)
    node_counts = Counter(attrs["node_type"] for attrs in nodes.values())
    extraction_status = []
    extraction_status_counts = Counter()
    for node_id in sorted(included_reason):
        doc = docs[node_id]
        if doc.node_type != "section":
            continue
        status = extraction_artifact_status(artifacts_dir, doc)
        extraction_status_counts[status] += 1
        extraction_status.append(
            {
                "path": str(doc.path.relative_to(root)),
                "status": status,
            }
        )
    missing_extractions = sorted(
        item["path"] for item in extraction_status if item["status"] != "completed"
    )
    unresolved_references = []
    for node_id in sorted(included_reason):
        doc = docs[node_id]
        if doc.node_type != "section":
            continue
        extraction = extractions.get(doc.path.stem)
        if not extraction:
            continue
        for ref in extraction.get("cross_references", []):
            if ref.get("target_node_ids"):
                continue
            unresolved_references.append(
                {
                    "source": node_id,
                    "target_raw": ref.get("target_raw", ""),
                    "target_canonical": ref.get("target_canonical", {}),
                    "relationship": ref.get("relationship", ""),
                }
            )

    summary = {
        "cluster_file": str(cluster_file.relative_to(root)),
        "seed_sections": [str(doc.path.relative_to(root)) for doc in seed_docs],
        "missing_seed_paths": missing_seed_paths,
        "node_counts": dict(node_counts),
        "edge_counts": dict(edge_counts),
        "term_similarity": similarity_summary,
        "extraction_status_counts": dict(extraction_status_counts),
        "extraction_status": extraction_status,
        "missing_extractions": missing_extractions,
        "unresolved_references": unresolved_references,
    }

    graphml_out = (root / args.graphml_out).resolve()
    summary_out = (root / args.summary_out).resolve()
    json_out = (root / args.json_out).resolve()
    graphml_out.parent.mkdir(parents=True, exist_ok=True)
    summary_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.parent.mkdir(parents=True, exist_ok=True)

    write_graphml(graphml_out, nodes, edges)
    summary_out.write_text(json.dumps(summary, indent=2))
    json_out.write_text(json.dumps(graph_data, indent=2))

    print(json.dumps(summary, indent=2))
    print(f"\nGraphML written to {graphml_out.relative_to(root)}")
    print(f"Graph JSON written to {json_out.relative_to(root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
