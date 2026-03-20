#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    from .query_graph import GraphStore, bm25_scores, tokenize
except ImportError:
    from query_graph import GraphStore, bm25_scores, tokenize


SECTION_EDGE_TYPES = {"REFERENCES", "CONTAINS"}
TERM_EDGE_TYPES = {"DEFINES", "USES_TERM", "SIMILAR_TO"}
SECTION_LEXICAL_WEIGHT = 6.0
TERM_LEXICAL_WEIGHT = 3.0
EMBEDDING_WEIGHT = 4.0
MAX_TERM_SIGNAL_PER_SECTION = 3.0
MAX_GRAPH_EXPANSION_PER_SECTION = 2.0

ROLE_FIT_BONUSES: dict[str, dict[str, float]] = {
    "definition": {
        "definitions": 1.5,
        "scope": 0.5,
        "operative": 0.25,
    },
    "operative": {
        "operative": 1.5,
        "scope": 0.75,
        "definitions": 0.15,
    },
    "preemption": {
        "operative": 1.25,
        "scope": 0.75,
        "definitions": 0.0,
    },
    "applicability": {
        "scope": 1.25,
        "operative": 0.75,
        "definitions": 0.0,
    },
}


@dataclass
class RetrievalResult:
    section_id: str
    score_breakdown: dict[str, float]
    matched_terms: set[str]
    expansion_paths: list[str]

    @property
    def score(self) -> float:
        return round(sum(self.score_breakdown.values()), 6)


def load_provisions(path: Path) -> list[dict[str, Any]]:
    records = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        records.append(json.loads(line))
    return records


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


def find_provisions_path(root: Path, bill_query: str) -> Path:
    bill_query = bill_query.lower()
    candidates = [
        path
        for path in (root / "artifacts" / "bill_parsing").glob("*/provisions.jsonl")
        if bill_query in str(path.parent.name).lower() or bill_query in str(path).lower()
    ]
    if not candidates:
        raise SystemExit(f"no parsed provisions matched {bill_query!r}")
    if len(candidates) > 1:
        names = ", ".join(str(path.relative_to(root)) for path in candidates[:5])
        raise SystemExit(f"multiple parsed provision files matched {bill_query!r}: {names}")
    return candidates[0]


def section_corpus(store: GraphStore) -> tuple[list[str], list[dict[str, Any]], list[list[str]]]:
    ids: list[str] = []
    records: list[dict[str, Any]] = []
    tokens: list[list[str]] = []
    for node in store.nodes.values():
        if node.get("node_type") != "Section":
            continue
        doc = store.docs.get(node["id"])
        text = "\n".join(
            part
            for part in [node.get("title", ""), node.get("subtitle", ""), doc.body if doc else ""]
            if part
        )
        ids.append(node["id"])
        records.append({"node": node, "text": text})
        tokens.append(tokenize(text))
    return ids, records, tokens


def term_corpus(store: GraphStore) -> tuple[list[str], list[dict[str, Any]], list[list[str]]]:
    ids: list[str] = []
    records: list[dict[str, Any]] = []
    tokens: list[list[str]] = []
    for node in store.nodes.values():
        if node.get("node_type") != "DefinedTerm":
            continue
        text = f"{node.get('term', '')}\n{node.get('definition_summary', '')}"
        ids.append(node["id"])
        records.append({"node": node, "text": text})
        tokens.append(tokenize(text))
    return ids, records, tokens


def top_scored(ids: list[str], scores: list[float], limit: int) -> list[tuple[str, float]]:
    pairs = [(node_id, float(score)) for node_id, score in zip(ids, scores) if score > 0]
    pairs.sort(key=lambda item: item[1], reverse=True)
    return pairs[:limit]


def scale_ranked_scores(pairs: list[tuple[str, float]], max_weight: float) -> list[tuple[str, float]]:
    if not pairs:
        return []
    top_score = max(score for _, score in pairs)
    if top_score <= 0:
        return []
    return [(node_id, round((score / top_score) * max_weight, 6)) for node_id, score in pairs]


def normalize_bill_query_text(provision: dict[str, Any], record: dict[str, Any]) -> str:
    parts = [
        record["chunk_text"],
        provision.get("summary"),
        provision.get("regulatory_subject"),
        provision.get("regulatory_entity"),
    ]
    parts.extend(ref for ref in provision.get("local_regulation_references", []))
    parts.extend(term["term"] for term in provision.get("defined_terms", []))
    return "\n".join(part for part in parts if part)


def collect_embedding_scores(
    query_text: str,
    texts_by_id: dict[str, str],
    limit: int,
) -> dict[str, float]:
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError:
        return {}

    model = SentenceTransformer("all-MiniLM-L6-v2")
    ids = list(texts_by_id)
    texts = [query_text] + [texts_by_id[node_id] for node_id in ids]
    embeddings = model.encode(texts, normalize_embeddings=True)
    query_embedding = embeddings[0]
    scores = embeddings[1:] @ query_embedding
    ranked = sorted(
        [(node_id, float(score)) for node_id, score in zip(ids, scores) if score > 0],
        key=lambda item: item[1],
        reverse=True,
    )[:limit]
    return {node_id: round(score, 6) for node_id, score in ranked}


def add_candidate(
    results: dict[str, RetrievalResult],
    section_id: str,
    signal: str,
    score: float,
    matched_term: str | None = None,
    expansion_path: str | None = None,
) -> None:
    if section_id not in results:
        results[section_id] = RetrievalResult(
            section_id=section_id,
            score_breakdown=defaultdict(float),
            matched_terms=set(),
            expansion_paths=[],
        )
    item = results[section_id]
    item.score_breakdown[signal] += score
    if matched_term:
        item.matched_terms.add(matched_term)
    if expansion_path and expansion_path not in item.expansion_paths:
        item.expansion_paths.append(expansion_path)


def term_section_degree_discount(store: GraphStore, term_id: str) -> float:
    linked_sections = {
        edge["source"]
        for edge in store.in_edges.get(term_id, [])
        if edge["type"] in {"USES_TERM", "DEFINES"}
        and store.nodes.get(edge["source"], {}).get("node_type") == "Section"
    }
    degree = max(len(linked_sections), 1)
    return round(1 / (degree**0.5), 6)


def expand_from_term(store: GraphStore, term_id: str, matched_term: str) -> list[tuple[str, str, float]]:
    expansions: list[tuple[str, str, float]] = []
    base_discount = term_section_degree_discount(store, term_id)
    for edge in store.in_edges.get(term_id, []):
        if edge["type"] == "USES_TERM":
            expansions.append((edge["source"], f"USES_TERM:{matched_term}", round(1.0 * base_discount, 6)))
        elif edge["type"] == "DEFINES":
            expansions.append((edge["source"], f"DEFINES:{matched_term}", round(0.75 * base_discount, 6)))

    for sim_edge in store.out_edges.get(term_id, []):
        if sim_edge["type"] != "SIMILAR_TO":
            continue
        neighbor_term_id = sim_edge["target"]
        weight = float(sim_edge.get("weight", 0.0))
        neighbor_discount = term_section_degree_discount(store, neighbor_term_id)
        for inbound in store.in_edges.get(neighbor_term_id, []):
            if inbound["type"] == "USES_TERM":
                expansions.append(
                    (
                        inbound["source"],
                        f"SIMILAR_TO:{matched_term}->{store.nodes[neighbor_term_id].get('term', neighbor_term_id)}",
                        round((0.35 + (0.45 * weight)) * neighbor_discount, 6),
                    )
                )
            elif inbound["type"] == "DEFINES":
                expansions.append(
                    (
                        inbound["source"],
                        f"SIMILAR_TO_DEFINE:{matched_term}->{store.nodes[neighbor_term_id].get('term', neighbor_term_id)}",
                        round((0.2 + (0.3 * weight)) * neighbor_discount, 6),
                    )
                )
    return expansions


def expand_sections(store: GraphStore, section_ids: set[str]) -> list[tuple[str, str, float]]:
    expansions: list[tuple[str, str, float]] = []
    for section_id in section_ids:
        for edge in store.out_edges.get(section_id, []):
            if edge["type"] == "REFERENCES" and edge["target"] in store.nodes and store.nodes[edge["target"]].get("node_type") == "Section":
                expansions.append((edge["target"], f"REFERENCES_OUT:{section_id}", 0.5))
        for edge in store.in_edges.get(section_id, []):
            if edge["type"] == "REFERENCES" and edge["source"] in store.nodes and store.nodes[edge["source"]].get("node_type") == "Section":
                expansions.append((edge["source"], f"REFERENCES_IN:{section_id}", 0.5))
    return expansions


def role_fit_bonus(provision_type: str | None, section_role: str | None) -> float:
    if not provision_type or not section_role:
        return 0.0
    return ROLE_FIT_BONUSES.get(provision_type, {}).get(section_role, 0.0)


def retrieve_for_provision(
    store: GraphStore,
    record: dict[str, Any],
    section_limit: int,
    term_limit: int,
    use_embeddings: bool,
) -> dict[str, Any]:
    provision = record["provision"]
    query_text = normalize_bill_query_text(provision, record)

    section_ids, section_records, section_tokens = section_corpus(store)
    term_ids, term_records, term_tokens = term_corpus(store)
    section_scores = bm25_scores(section_tokens, tokenize(query_text))
    term_query_text = " ".join(
        part
        for part in [
            provision.get("regulatory_subject"),
            provision.get("summary"),
            " ".join(term["term"] for term in provision.get("defined_terms", [])),
        ]
        if part
    )
    term_scores = bm25_scores(term_tokens, tokenize(term_query_text or query_text))

    results: dict[str, RetrievalResult] = {}
    initial_sections: set[str] = set()

    for section_id, score in scale_ranked_scores(
        top_scored(section_ids, section_scores, section_limit),
        SECTION_LEXICAL_WEIGHT,
    ):
        add_candidate(results, section_id, "lexical_section", score)
        initial_sections.add(section_id)

    term_matches = scale_ranked_scores(
        top_scored(term_ids, term_scores, term_limit),
        TERM_LEXICAL_WEIGHT,
    )
    for term_id, score in term_matches:
        term_label = store.nodes[term_id].get("term", term_id)
        best_paths_by_section: dict[str, tuple[float, str]] = {}
        for section_id, path, path_score in expand_from_term(store, term_id, term_label):
            contribution = round(score * path_score, 6)
            previous = best_paths_by_section.get(section_id)
            if previous is None or contribution > previous[0]:
                best_paths_by_section[section_id] = (contribution, path)

        for section_id, (contribution, path) in best_paths_by_section.items():
            add_candidate(
                results,
                section_id,
                "term_graph",
                contribution,
                matched_term=term_label,
                expansion_path=path,
            )
            initial_sections.add(section_id)

    if use_embeddings:
        section_texts = {record["node"]["id"]: record["text"] for record in section_records}
        embedding_scores = scale_ranked_scores(
            list(collect_embedding_scores(query_text, section_texts, section_limit).items()),
            EMBEDDING_WEIGHT,
        )
        for section_id, score in embedding_scores:
            add_candidate(results, section_id, "embedding_section", score)
            initial_sections.add(section_id)

    for section_id, path, bonus in expand_sections(store, initial_sections):
        add_candidate(results, section_id, "graph_expansion", bonus, expansion_path=path)

    for item in results.values():
        if item.score_breakdown.get("term_graph", 0.0) > MAX_TERM_SIGNAL_PER_SECTION:
            item.score_breakdown["term_graph"] = MAX_TERM_SIGNAL_PER_SECTION
        if item.score_breakdown.get("graph_expansion", 0.0) > MAX_GRAPH_EXPANSION_PER_SECTION:
            item.score_breakdown["graph_expansion"] = MAX_GRAPH_EXPANSION_PER_SECTION

        section_role = store.nodes[item.section_id].get("section_role")
        bonus = role_fit_bonus(provision.get("provision_type"), section_role)
        if bonus > 0:
            item.score_breakdown["role_fit"] += bonus

    ranked = sorted(results.values(), key=lambda item: item.score, reverse=True)
    candidate_payload = []
    for item in ranked:
        node = store.nodes[item.section_id]
        candidate_payload.append(
            {
                "section_id": item.section_id,
                "title": node.get("title"),
                "subtitle": node.get("subtitle"),
                "path": node.get("path"),
                "score": item.score,
                "score_breakdown": dict(item.score_breakdown),
                "matched_terms": sorted(item.matched_terms),
                "expansion_paths": item.expansion_paths,
            }
        )

    return {
        "chunk_id": record["chunk_id"],
        "section_label": record["section_label"],
        "provision_type": provision.get("provision_type"),
        "action_type": provision.get("action_type"),
        "target_code": provision.get("target_code"),
        "summary": provision.get("summary"),
        "query_text": query_text,
        "candidates": candidate_payload,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("bill", help="Bill id or provision artifact path fragment")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--graph",
        type=Path,
        default=Path("artifacts/sb543_local_cluster.graph.json"),
    )
    parser.add_argument(
        "--section-limit",
        type=int,
        default=8,
    )
    parser.add_argument(
        "--term-limit",
        type=int,
        default=8,
    )
    parser.add_argument(
        "--chunk-ids",
        nargs="*",
        default=None,
        help="Optional subset of parsed chunk ids to retrieve for",
    )
    parser.add_argument(
        "--include-types",
        nargs="*",
        default=["operative", "definition", "preemption"],
        help="Provision types to include",
    )
    parser.add_argument(
        "--use-embeddings",
        action="store_true",
        help="Use local sentence-transformers similarity if available",
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=Path("artifacts/retrieval"),
    )
    args = parser.parse_args()

    root = args.root.resolve()
    provisions_path = find_provisions_path(root, args.bill)
    records = load_provisions(provisions_path)
    if args.chunk_ids:
        wanted = set(args.chunk_ids)
        records = [record for record in records if record["chunk_id"] in wanted]
    include_types = set(args.include_types)
    records = [record for record in records if record["provision"].get("provision_type") in include_types]
    if not records:
        raise SystemExit("no parsed provisions matched the requested filters")

    store = GraphStore.load(root, args.graph)
    bill_id = records[0]["bill_id"].lower()
    artifacts_dir = (root / args.artifacts_dir / bill_id).resolve()
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    results_path = artifacts_dir / "retrieval.jsonl"
    existing_results = load_existing_jsonl(results_path, "chunk_id")

    summary: list[dict[str, Any]] = []
    for record in records:
        retrieval = retrieve_for_provision(
            store,
            record,
            args.section_limit,
            args.term_limit,
            args.use_embeddings,
        )
        existing_results[retrieval["chunk_id"]] = retrieval
        summary.append(
            {
                "chunk_id": retrieval["chunk_id"],
                "section_label": retrieval["section_label"],
                "provision_type": retrieval["provision_type"],
                "action_type": retrieval["action_type"],
                "candidate_count": len(retrieval["candidates"]),
                "top_candidates": retrieval["candidates"][:5],
            }
        )

    all_records = load_provisions(provisions_path)
    ordered_results = [
        existing_results[record["chunk_id"]]
        for record in all_records
        if record["chunk_id"] in existing_results
    ]
    results_path.write_text("".join(json.dumps(record) + "\n" for record in ordered_results))

    print(json.dumps(summary, indent=2))
    print(f"\nDetailed results written to {results_path.relative_to(root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
