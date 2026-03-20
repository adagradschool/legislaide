# Conflict Detection Query Pipeline

## Overview

This document describes how to analyze an incoming state or federal law against a municipal code knowledge graph to detect conflicts. It assumes the graph has already been generated per `graph_generation_method.md`.

The pipeline has three stages:

1. **Law parsing** — decompose the incoming law into classified provisions.
2. **Provision-driven retrieval** — for each provision, query the graph to find relevant municipal code sections.
3. **Iterative analysis** — the RLM traverses the graph, reads candidate sections, and reasons about conflicts, accumulating context across provisions.

The law is the iterator. The graph is the database. Each provision drives a focused search-and-analyze cycle. This is deliberately not graph-against-graph — the two structures have fundamentally different densities and the conflicts are semantic, not structural.

---

## Stage 1: Law Parsing

### Structure of a California State Bill

California bills follow a predictable structure. A bill like SB 634 (Local government: homelessness) contains:

| Component | Example from SB 634 | Search relevance |
|---|---|---|
| Legislative findings | "As of 2024, on any given night, over 187,000 people are experiencing homelessness..." | Context only — too broad and abstract for direct search |
| Legislative intent | "It is, therefore, the intent of the Legislature..." | Context only — informs conflict interpretation |
| Operative sections | "a local jurisdiction shall not adopt a local ordinance, or enforce an existing ordinance, that prohibits a person or organization from providing support services..." | **Primary search unit** |
| Definitions | "'Act related to basic survival' includes, but is not limited to..." | **Triggers term-based graph traversal** |
| Applicability / preemption | "This bill applies to all cities, including charter cities" | **Modifies conflict interpretation** — not a search unit itself |
| Effective date / severability | Standard boilerplate | Not relevant for search |

### Chunking the Law

Split the bill on its section boundaries. California bills are already divided into numbered sections (SECTION 1, SEC. 2, etc.). Each section typically performs one action — adds a code section, amends a provision, or makes a declaration.

For SB 634, this produces three chunks:

- **SEC. 1**: Legislative findings and intent (13 subsections of findings + 2 subsections of intent)
- **SEC. 2**: Operative provision (adds Government Code § 53069.44) with definitions
- **SEC. 3**: Applicability clause (declares statewide concern, applies to charter cities)

For a complex bill like SB 707 (Open meetings), which amends 11 existing code sections and adds 7 new ones, this produces ~20+ chunks, each targeting a different Government Code section.

### Classifying Each Chunk

Send each chunk through an LLM to extract structured data. This can be done as a single batch call (one line per chunk) or synchronously for a small bill.

**Extraction schema for law provisions:**

```json
{
  "provision_type": "finding|definition|operative|applicability|preemption|severability|effective_date",
  "action_type": "mandate|prohibit|permit|preempt|define|amend|repeal|null",
  "target_code": "the state code being added to or amended (e.g., 'Government Code Section 53069.44')",
  "regulatory_subject": "what activity or thing this provision regulates",
  "regulatory_entity": "who is subject (e.g., 'local jurisdictions', 'property owners')",
  "defined_terms": [
    {"term": "...", "definition_summary": "..."}
  ],
  "preemption_scope": {
    "applies_to_charter_cities": true,
    "declared_statewide_concern": true,
    "allows_stricter_local_laws": false,
    "preemption_text": "verbatim preemption language or null"
  },
  "local_regulation_references": [
    "any mention of local ordinances, municipal codes, or local jurisdiction authority"
  ],
  "thresholds": [
    {"type": "...", "value": null, "unit": null}
  ]
}
```

**Example output for SB 634, SEC. 2:**

```json
{
  "provision_type": "operative",
  "action_type": "prohibit",
  "target_code": "Government Code Section 53069.44",
  "regulatory_subject": "local ordinances restricting services to homeless persons",
  "regulatory_entity": "local jurisdictions (city, county, city and county, special district)",
  "defined_terms": [
    {
      "term": "act related to basic survival",
      "definition_summary": "eating, drinking, sleeping, protection from elements, personal health and hygiene — excludes distribution of plywood or heavy construction materials"
    },
    {
      "term": "homeless",
      "definition_summary": "as defined in Section 578.3 of Title 24 of the Code of Federal Regulations (as of January 10, 2019)"
    },
    {
      "term": "local jurisdiction",
      "definition_summary": "a city, county, city and county, or special district"
    },
    {
      "term": "support services",
      "definition_summary": "nonhousing services described in paragraph (4) of subdivision (e) of Section 50243 of the Health and Safety Code"
    }
  ],
  "preemption_scope": {
    "applies_to_charter_cities": false,
    "declared_statewide_concern": false,
    "allows_stricter_local_laws": false,
    "preemption_text": "Notwithstanding any other law, a local jurisdiction shall not adopt a local ordinance, or enforce an existing ordinance, that prohibits..."
  },
  "local_regulation_references": [
    "a local jurisdiction shall not adopt a local ordinance, or enforce an existing ordinance"
  ],
  "thresholds": []
}
```

**Example output for SB 634, SEC. 3:**

```json
{
  "provision_type": "preemption",
  "action_type": "preempt",
  "target_code": null,
  "regulatory_subject": "approach to ending homelessness",
  "regulatory_entity": "all cities, including charter cities",
  "defined_terms": [],
  "preemption_scope": {
    "applies_to_charter_cities": true,
    "declared_statewide_concern": true,
    "allows_stricter_local_laws": false,
    "preemption_text": "ensuring a compassionate, evidence-based approach to ending homelessness is a matter of statewide concern rather than a municipal affair"
  },
  "local_regulation_references": [
    "applies to all cities, including charter cities"
  ],
  "thresholds": []
}
```

### Generating Search Representations

For each operative provision, produce the artifacts that drive graph retrieval:

1. **Embedding vector** — embed the provision text with the same model used for municipal code sections.
2. **Topic tags** — map the extracted `regulatory_subject` to the controlled taxonomy used in the graph.
3. **Defined term queries** — if the provision defines or redefines a term, flag it for term-based graph traversal.
4. **Preemption context** — carried forward from applicability/preemption provisions, attached to all subsequent operative provisions during analysis.

---

## Stage 2: Provision-Driven Retrieval

### Processing Order

Provisions are not all processed at once. The order matters because earlier provisions establish context that later provisions depend on.

**Pass 1 — Definitions.** Process all `definition` provisions first. For each:

```
For each defined term in the provision:
    Query graph: which sections USES_TERM this term?
    Query graph: which terms are SIMILAR_TO this term (weight > 0.7)?
    For each similar term:
        Query graph: which sections USES_TERM the similar term?
    Store all affected section IDs as mandatory candidates
```

For SB 634, the defined terms ("act related to basic survival," "homeless," "support services," "local jurisdiction") are new state-level definitions. The graph traversal here checks whether any Mountain View code sections use these same terms or similar terms. If Mountain View has a section that defines "homeless" differently, that's a definitional divergence conflict.

**Pass 2 — Preemption and applicability.** Process these next. They don't generate graph queries — they generate context that modifies conflict interpretation:

```
preemption_context = {
    "applies_to_charter_cities": true,   # from SEC. 3
    "declared_statewide_concern": true,   # from SEC. 3
    "allows_stricter_local_laws": false,  # inferred from SEC. 2
    "preemption_text": "..."              # verbatim
}
```

This context is attached to every operative provision during Pass 3. Mountain View is a charter city, so the `applies_to_charter_cities: true` flag is critical — it means Mountain View cannot invoke its charter authority to override this law.

**Pass 3 — Operative provisions.** The main loop. For each operative provision, run multi-signal retrieval against the graph.

### Multi-Signal Retrieval Per Provision

For each operative provision, three retrieval passes run in parallel:

**Signal 1: Embedding similarity.**

```
candidates_embed = graph.search_similar(
    query=provision.text,
    top_k=30
)
```

Returns the 30 municipal code sections whose embeddings are closest to the provision text. Catches semantic matches even when terminology differs.

**Signal 2: Topic + action type filter.**

```
candidates_topic = graph.search_by_topic_and_action(
    topics=provision.topics,
    conflicting_action_types=invert(provision.action_type)
)
```

Where `invert()` maps:
- provision `prohibit` → look for sections with `mandate` or `permit` on the same subject
- provision `mandate` → look for sections with `prohibit` or `exempt`
- provision `permit` → look for sections with `prohibit`
- provision `preempt` → look for any sections that `regulate` the same subject

This is a structured graph query traversing REGULATES edges, not a text search.

**Signal 3: Term-based expansion.**

```
candidates_term = set()
for term in provision.defined_terms_affected:
    sections_using = graph.get_sections_using_term(term)
    candidates_term.update(sections_using)

    similar_terms = graph.get_similar_terms(term, min_weight=0.7)
    for sim_term in similar_terms:
        sections_using_sim = graph.get_sections_using_term(sim_term)
        candidates_term.update(sections_using_sim)
```

### Graph Expansion

After the three signals are unioned, expand the candidate set by traversing edges:

```
expanded = set()
for section_id in all_candidates:
    # Sections this one references
    refs = graph.neighbors(section_id, edge_type="REFERENCES")
    expanded.update(refs)

    # Sections that reference this one (reverse edges)
    reverse_refs = graph.neighbors(section_id, edge_type="REFERENCES", direction="inbound")
    expanded.update(reverse_refs)

    # Sections sharing defined terms
    terms_used = graph.neighbors(section_id, edge_type="USES_TERM")
    for term in terms_used:
        co_users = graph.neighbors(term, edge_type="USES_TERM", direction="inbound")
        expanded.update(co_users)

all_candidates.update(expanded)
```

Expansion ensures that if Section A is retrieved and it references Section B, Section B is also analyzed even if it didn't match any retrieval signal directly. This catches the definitional chain conflicts and cross-reference dependency conflicts discussed in the graph generation document.

### Deduplication and Prioritization

After all signals and expansion, deduplicate and attach retrieval metadata:

```
for section_id in all_candidates:
    relevance = {
        "section_id": section_id,
        "signals": [],
        "priority": 0
    }
    if section_id in candidates_embed:
        relevance["signals"].append("embedding")
        relevance["priority"] += 1
    if section_id in candidates_topic:
        relevance["signals"].append("topic_action")
        relevance["priority"] += 2  # higher weight — structured match
    if section_id in candidates_term:
        relevance["signals"].append("term")
        relevance["priority"] += 2
    if section_id in expanded:
        relevance["signals"].append("graph_expansion")
        relevance["priority"] += 0.5
```

Sections matching multiple signals are analyzed first. Sections matching only via graph expansion are analyzed last (or skipped if the analysis budget is exhausted).

---

## Stage 3: Iterative Analysis via RLM

### Why the RLM, Not a Single LLM Call

For a narrowly targeted law like SB 634 (3 sections, 1 operative provision), you could concatenate all candidates into one prompt and ask an LLM for conflicts. But for a complex law like SB 707 (20+ sections amending teleconference rules), the total context — law text plus all candidate municipal code sections plus preemption context — can easily exceed 100K tokens. The RLM scaffold handles this by letting the model interact with the context programmatically, pulling only what it needs at each step.

### RLM Environment Setup

The RLM is initialized with:

1. **The parsed law** — all provisions with their classifications, loaded as a variable.
2. **The graph API** — functions the RLM can call from the REPL to query the graph.
3. **The preemption context** — established in Pass 2, available as a variable.
4. **An accumulator** — a dictionary where the RLM stores findings across iterations.

```python
# Pre-loaded in the REPL environment before the RLM starts
law = load_parsed_law("SB634")
preemption = law.preemption_context
findings = {"conflicts": [], "tensions": [], "examined": set()}
```

### The Analysis Loop

For each operative provision, the RLM executes a cycle of graph queries and sub-LM analysis calls:

```python
provision = law.operative_provisions[i]
candidates = retrieval_results[provision.id]  # from Stage 2

# Sort by priority (multi-signal matches first)
candidates.sort(key=lambda c: c["priority"], reverse=True)

for candidate in candidates:
    section_id = candidate["section_id"]

    # Skip if already examined for a previous provision
    if section_id in findings["examined"]:
        continue
    findings["examined"].add(section_id)

    # Read the section from the graph
    section = graph.read_section(section_id)
    context = graph.get_context(section_id)

    # Sub-LM call: analyze the pair
    analysis = llm_query(f"""
        Analyze whether this state law provision conflicts with
        this municipal code section.

        STATE LAW PROVISION:
        Bill: {law.title}
        Action: {provision.action_type}
        Text: {provision.text}

        PREEMPTION CONTEXT:
        Applies to charter cities: {preemption.applies_to_charter_cities}
        Statewide concern: {preemption.declared_statewide_concern}
        Allows stricter local laws: {preemption.allows_stricter_local_laws}

        MUNICIPAL CODE SECTION:
        Section: {section.title} — {section.subtitle}
        Located in: {context.chapter} > {context.article} > {context.division}
        Action types: {section.regulatory_actions}
        Has savings clause: {section.savings_clause}
        Text: {section.full_text}

        Analyze for:
        1. Direct contradiction (section prohibits what law permits, or vice versa)
        2. Threshold disagreement (different numeric limits on same subject)
        3. Preemption (law explicitly overrides local authority in this area)
        4. Definitional divergence (same term defined differently)

        Return one of:
        - CONFLICT: {{type, confidence 0-1, explanation}}
        - TENSION: {{type, confidence 0-1, explanation}}
        - NO_CONFLICT: {{brief reason}}
    """)

    if analysis.startswith("CONFLICT"):
        findings["conflicts"].append({
            "provision": provision.id,
            "section": section_id,
            "analysis": analysis
        })
    elif analysis.startswith("TENSION"):
        findings["tensions"].append({
            "provision": provision.id,
            "section": section_id,
            "analysis": analysis
        })
```

### Adaptive Depth: When to Go Deeper

The RLM doesn't mechanically analyze every candidate. It adapts based on what it finds:

**If a conflict is found** — follow the section's cross-reference chain. Read all REFERENCES neighbors to check whether the conflict propagates:

```python
if analysis.startswith("CONFLICT"):
    # Check: do referenced sections amplify or mitigate the conflict?
    refs = graph.neighbors(section_id, edge_type="REFERENCES")
    for ref_id in refs:
        ref_section = graph.read_section(ref_id)
        # Sub-LM call to assess whether this reference changes the conflict
        ...
```

**If a section has a savings clause** — the RLM should note this and assess whether the clause actually resolves the conflict or merely expresses intent:

```python
if section.savings_clause.present:
    # Sub-LM call: does the savings clause actually resolve this?
    savings_analysis = llm_query(f"""
        This section contains a savings clause: "{section.savings_clause.text}"

        Does this clause resolve the identified conflict with the
        state law provision, or is the conflict too direct for the
        savings clause to cure?

        A savings clause that says "not intended to conflict" does
        not resolve a direct contradiction where the section prohibits
        what the state law permits. It can help with interpretive
        ambiguities.
    """)
```

**If the provision implies cumulative analysis** — when the law uses language like "cumulative effect," "total regulatory burden," or "conditions that collectively make infeasible," switch from pairwise analysis to aggregate:

```python
if provision.implies_cumulative_analysis:
    # Gather ALL thresholds on this subject
    all_thresholds = graph.get_thresholds(subject=provision.regulatory_subject)
    all_fees = [t for t in all_thresholds if t["threshold_type"] == "fee"]
    all_time_limits = [t for t in all_thresholds if t["threshold_type"] == "time"]

    # Sub-LM call: assess cumulative effect
    cumulative = llm_query(f"""
        This law provision concerns the cumulative regulatory burden
        on {provision.regulatory_subject}.

        The municipal code imposes these fees:
        {all_fees}

        And these time limits:
        {all_time_limits}

        Does the combined effect create a conflict with the law's
        stated objective?
    """)
```

### Cross-Provision Aggregation

After all provisions have been individually analyzed, the RLM runs a final pass to catch interactions between provisions:

```python
# After processing all operative provisions:

# 1. Definition + operative interactions
# If provision A redefines "homeless" AND provision B preempts local
# regulation of services to homeless persons, sections affected by
# BOTH the redefinition and the preemption are at compound risk.
definition_affected = set(definition_pass_results.keys())
operative_affected = set()
for pf in findings["conflicts"] + findings["tensions"]:
    operative_affected.add(pf["section"])

compound_risk = definition_affected & operative_affected
if compound_risk:
    # Flag these for elevated review
    ...

# 2. Multi-provision conflict
# Multiple provisions of the same law may each tension with different
# aspects of the same section. Individually these may be tensions,
# but together they may constitute a conflict.
section_to_findings = {}
for f in findings["tensions"]:
    section_to_findings.setdefault(f["section"], []).append(f)

for section_id, tension_list in section_to_findings.items():
    if len(tension_list) >= 2:
        # Sub-LM call: do these tensions compound into a conflict?
        compound_analysis = llm_query(f"""
            This municipal code section has been flagged for tension
            with {len(tension_list)} different provisions of {law.title}:

            {[t["analysis"] for t in tension_list]}

            Taken together, do these tensions constitute a conflict?
        """)
```

---

## Concrete Walkthrough: SB 634 vs. Mountain View Code

### Parsing

SB 634 parses into 3 chunks:
- SEC. 1 → `finding` (skipped for search)
- SEC. 2 → `operative` + `definition` (primary search unit)
- SEC. 3 → `preemption` (establishes context)

### Preemption Context

From SEC. 3: `applies_to_charter_cities: true`, `declared_statewide_concern: true`. Mountain View is a charter city, so this law applies to it.

### Retrieval for SEC. 2

The operative provision: "a local jurisdiction shall not adopt a local ordinance, or enforce an existing ordinance, that prohibits a person or organization from providing support services ... to a person who is homeless."

**Embedding search** would return sections related to homelessness, public services, and ordinance enforcement.

**Topic search** with `action_type: prohibit` and subjects related to homelessness, public welfare, food distribution, parks regulation. The `invert()` mapping looks for municipal code sections that `mandate` or `permit` restrictions on these activities.

**Term search** for "support services," "homeless," "act related to basic survival" — checking whether Mountain View's code uses these terms or similar ones.

### Expected Candidates

The retrieval would surface sections from:
- Chapter 38 (Regulating the Use of City Parks) — if any sections restrict food distribution or services in parks
- Chapter 22 (Parades, Special Events) — if event permit requirements could restrict organized aid
- Chapter 27 (Streets and Sidewalks) — if sidewalk use regulations could restrict outreach activities
- Chapter 21 (Miscellaneous Offenses) — if any nuisance or conduct ordinances could be characterized as prohibiting aid to homeless persons

### Analysis

For each candidate section, the RLM asks: does this section, as applied, prohibit providing support services to homeless persons? With the preemption context established (statewide concern, applies to charter cities), any Mountain View ordinance that could be interpreted as restricting the provision of food, water, blankets, medical care, or legal services to homeless persons would be flagged as a potential conflict.

---

## Cost Profile

| Component | Per-law cost | Notes |
|---|---|---|
| Law parsing (LLM classification) | ~$0.01–0.05 | 5–15 chunks × 1 call each |
| Embedding generation | ~$0.001 | 5–15 vectors |
| Graph queries | $0.00 | Local computation |
| Analysis (sub-LM calls) | ~$0.50–5.00 | Depends on candidate count and depth |
| **Total per law** | **~$0.50–5.00** | Dominated by analysis sub-calls |

The graph is never re-indexed. The 100th law costs the same as the 1st.
