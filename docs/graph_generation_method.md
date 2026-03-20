# Municipal Code Graph Generation Method

## Overview

This document describes a method for generating a knowledge graph from the Mountain View, CA Code of Ordinances. The graph is designed to support conflict detection between municipal code sections and incoming state/federal laws. It is built entirely through inference — no model training is required.

The corpus consists of 3,461 markdown files (2,931 of which are operative sections) exported from Municode on March 16, 2026. Each file contains YAML frontmatter with structured metadata and a markdown body with the legal text.

The generation pipeline has three stages:

1. **Deterministic extraction** — structural CONTAINS edges parsed from `node_id` metadata. This is the only code-only phase.
2. **LLM batch extraction** — all semantic content (regulatory primitives, defined terms, topic classifications, cross-references, savings clauses, and ordinance history) extracted via the OpenAI Batch API in a single batch job.
3. **Embedding-based similarity** — SIMILAR_TO edges between defined terms, computed locally with no API cost.

---

## Ontology

### Node Types

#### Section

The atomic unit of law. Each section is a leaf node in the code hierarchy containing operative legal text.

| Attribute | Type | Description |
|---|---|---|
| `section_id` | string | Unique identifier from Municode (e.g., `PTIITHCO_CH21MIOFSMRE_ARTVSASTFIREVE_S21.82SASTFIVE`) |
| `title` | string | Section number (e.g., `SEC. 21.82.`) |
| `subtitle` | string | Descriptive name (e.g., `Safe storage of firearms in vehicles.`) |
| `full_text` | string | Complete text of the section |
| `embedding` | float[] | Dense vector from embedding model |
| `ordinance_date` | string | Most recent ordinance date (e.g., `3/8/22`) |
| `has_savings_clause` | boolean | Whether the section contains preemption-aware language |
| `url` | string | Municode URL for human reference |

Example:
```json
{
  "section_id": "PTIITHCO_CH21MIOFSMRE_ARTVSASTFIREVE_S21.82SASTFIVE",
  "title": "SEC. 21.82.",
  "subtitle": "Safe storage of firearms in vehicles.",
  "ordinance_date": "3/8/22",
  "has_savings_clause": true,
  "url": "https://library.municode.com/CA/Mountain_View/codes/Code_of_Ordinances?nodeId=PTIITHCO_CH21MIOFSMRE_ARTVSASTFIREVE_S21.82SASTFIVE"
}
```

#### Container

Organizational groupings that are not themselves operative law: parts, chapters, articles, and divisions. They carry topic identity that child sections inherit.

| Attribute | Type | Description |
|---|---|---|
| `container_id` | string | Unique identifier (e.g., `PTIITHCO_CH36ZO`) |
| `level` | enum | `part`, `chapter`, `article`, `division` |
| `title` | string | Container label (e.g., `CHAPTER 36`) |
| `subtitle` | string | Topic name (e.g., `ZONING`) |
| `topic_label` | string | Normalized topic tag |

#### DefinedTerm

A legal term whose meaning is established by a specific section. First-class node to enable definitional chain traversal.

| Attribute | Type | Description |
|---|---|---|
| `term` | string | The defined term (e.g., `accessory dwelling unit`) |
| `definition_summary` | string | Plain-language summary of the definition |
| `defining_section_id` | string | Section that establishes the definition |

#### RegulatedSubject

An activity or thing that the code regulates. Drawn from a controlled taxonomy of 40–60 topics.

| Attribute | Type | Description |
|---|---|---|
| `subject_id` | string | Normalized identifier (e.g., `firearm_storage`) |
| `label` | string | Human-readable label (e.g., `Firearm storage`) |
| `description` | string | Scope note |

#### RegulatedEntity

A class of persons or organizations subject to regulation.

| Attribute | Type | Description |
|---|---|---|
| `entity_id` | string | Normalized identifier (e.g., `property_owner`) |
| `label` | string | Human-readable label (e.g., `Property owner`) |

#### Provision

A discrete operative clause of an incoming state or federal law. Created during analysis, not during graph generation.

| Attribute | Type | Description |
|---|---|---|
| `provision_id` | string | Unique identifier |
| `parent_law_id` | string | The law this provision belongs to |
| `text` | string | Full text of the provision |
| `action_type` | enum | `mandate`, `prohibit`, `permit`, `preempt`, `define` |
| `embedding` | float[] | Dense vector |
| `effective_date` | string | When the provision takes effect |

#### Law

Parent container for provisions. Created during analysis.

| Attribute | Type | Description |
|---|---|---|
| `law_id` | string | Identifier (e.g., `AB1078`, `SB634`) |
| `title` | string | Full title of the law |
| `jurisdiction` | enum | `state`, `federal` |
| `status` | enum | `enacted`, `pending`, `vetoed` |
| `effective_date` | string | Effective date |

---

### Edge Types

#### Structural Edges

**CONTAINS** — Directed edge from a Container to its children (other Containers or Sections). Represents the code's hierarchical organization.

| Attribute | Type | Description |
|---|---|---|
| `parent_id` | string | Container node |
| `child_id` | string | Child Container or Section |

Example: `PTIITHCO_CH36ZO` → CONTAINS → `PTIITHCO_CH36ZO_ARTIIIGERESPPREXIN`

**REFERENCES** — Directed edge from one Section to another, representing an explicit textual cross-reference.

| Attribute | Type | Description |
|---|---|---|
| `source_id` | string | Referencing section |
| `target_id` | string | Referenced section |
| `reference_type` | enum | `definitional`, `procedural`, `conditional`, `exemptive` |
| `reference_text` | string | The raw citation text |

Example: SEC. 36.06.50 references Chapter 8 (Buildings) when stating that structures are exempt only if they are "not required to have building or grading permits by Chapter 8."

**AMENDS** — Directed edge from an ordinance to the section it modifies.

| Attribute | Type | Description |
|---|---|---|
| `ordinance` | string | Ordinance citation (e.g., `Ord. No. 2.22, § 1`) |
| `section_id` | string | Amended section |
| `date` | string | Effective date |

#### Semantic Edges

**DEFINES** — Directed edge from a Section to a DefinedTerm. The section establishes the legal meaning of the term.

Example: The section defining "accessory dwelling unit" in Chapter 36, Division 10 → DEFINES → DefinedTerm("accessory dwelling unit").

**USES_TERM** — Directed edge from a Section to a DefinedTerm. The section uses the term without defining it.

Example: SEC. 8.18.05 (Building review process) uses the term "accessory dwelling unit" as defined in Division 10 of Chapter 36. SEC. 8.18.05 → USES_TERM → DefinedTerm("accessory dwelling unit").

**SIMILAR_TO** — Undirected, weighted edge between two DefinedTerms that are semantically related.

| Attribute | Type | Description |
|---|---|---|
| `weight` | float | Cosine similarity between definition embeddings (0.0–1.0) |

Weight interpretation:
- **0.9–1.0**: True synonyms. Same concept, different surface labels.
- **0.7–0.9**: Overlapping scope. Closely related but potentially distinguishable definitions.
- **0.5–0.7**: Same semantic neighborhood. Related enough to warrant retrieval expansion, but clearly distinct concepts.

**REGULATES** — Directed edge from a Section to a RegulatedSubject.

| Attribute | Type | Description |
|---|---|---|
| `action_type` | enum | `mandate`, `prohibit`, `permit`, `tax`, `exempt`, `define`, `procedural` |
| `conditions` | string | Circumstances under which the regulation applies |

Example: SEC. 21.82 → REGULATES → RegulatedSubject("firearm_storage"), with `action_type: "prohibit"` and `conditions: "overnight storage in unattended vehicles"`.

**APPLIES_TO** — Directed edge from a Section to a RegulatedEntity.

| Attribute | Type | Description |
|---|---|---|
| `scope` | enum | `universal`, `conditional`, `exempt` |

Example: SEC. 21.82 → APPLIES_TO → RegulatedEntity("all_persons"), `scope: "universal"`. Also: SEC. 21.82 → APPLIES_TO → RegulatedEntity("peace_officers"), `scope: "exempt"`.

**SETS_THRESHOLD** — Directed edge from a Section to a RegulatedSubject, recording a specific numeric or categorical constraint.

| Attribute | Type | Description |
|---|---|---|
| `threshold_type` | enum | `distance`, `fee`, `time`, `size`, `quantity`, `height` |
| `value` | number | Numeric value |
| `unit` | string | Unit of measurement (e.g., `feet`, `dollars`, `days`, `sq_ft`) |

Example: SEC. 36.06.50(b) → SETS_THRESHOLD → RegulatedSubject("accessory_structures"), with `threshold_type: "size"`, `value: 120`, `unit: "sq_ft"`.

#### Analytical Edges (Generated During Conflict Detection)

**RELEVANT_TO** — Directed edge from a Provision to a Section. Created during retrieval.

| Attribute | Type | Description |
|---|---|---|
| `retrieval_method` | enum | `embedding`, `bm25`, `graph_expansion` |
| `similarity_score` | float | Relevance score |

**CONFLICTS_WITH** — Directed edge from a Provision to one or more Sections. Created during analysis.

| Attribute | Type | Description |
|---|---|---|
| `conflict_type` | enum | `direct_contradiction`, `threshold_disagreement`, `preemption`, `definitional_divergence`, `cumulative_effect` |
| `confidence` | float | Confidence score (0.0–1.0) |
| `explanation` | string | Natural language explanation of the conflict |

**TENSIONS_WITH** — Weaker variant of CONFLICTS_WITH, flagging potential issues for human review.

---

## Generation Pipeline

### Phase 1: Deterministic Extraction

This phase requires no LLM calls. Its only job is building the CONTAINS edges from the `node_id` metadata — the one piece of the graph that is already fully encoded in the data structure.

#### 1.1 Build CONTAINS Edges

Parse each file's `node_id` field. Split on underscores to reconstruct the tree hierarchy.

```python
# Example: reconstruct parentage from node_id
node_id = "PTIITHCO_CH36ZO_ARTIIIGERESPPREXIN_DIV2ALLAUSPERE_S36.06.50EXZOPERE"
segments = node_id.split("_")
# segments: ['PTIITHCO', 'CH36ZO', 'ARTIIIGERESPPREXIN', 'DIV2ALLAUSPERE', 'S36.06.50EXZOPERE']

# Parent is all segments except the last
parent_id = "_".join(segments[:-1])
# parent_id: 'PTIITHCO_CH36ZO_ARTIIIGERESPPREXIN_DIV2ALLAUSPERE'

# Create CONTAINS edge: parent_id -> node_id
```

Applied across all 3,461 files, this produces the full structural tree. Everything else — cross-references, savings clauses, ordinance history, regulatory primitives — is extracted by the LLM in Phase 2.

---

### Phase 2: LLM Batch Extraction

This phase uses the OpenAI Batch API to extract **all semantic content** from the 2,931 sections in a single batch job. This includes regulatory primitives, defined terms, topic classifications, cross-references (with typed relationships), savings clause detection, and ordinance history — everything except the CONTAINS edges from Phase 1. Consolidating all extraction into one LLM call per section (rather than splitting between regex and LLM) produces better results because the LLM understands context around citations that patterns cannot parse, such as "the applicable provisions of Chapter 14, Division 10" or "as set forth in Chapter 36, Article XVI, Division 8 of the City Code."

The Batch API provides a 50% cost discount and processes requests asynchronously within 24 hours (typically 1–2 hours for this volume).

#### 2.1 Generate the Topic Taxonomy

Before extracting per-section data, bootstrap a controlled vocabulary of regulatory subjects from the 47 chapter titles. This is a small preliminary batch.

**Input JSONL** (`taxonomy_batch.jsonl`):

```jsonl
{"custom_id": "taxonomy_CH1", "method": "POST", "url": "/v1/chat/completions", "body": {"model": "gpt-4o-mini", "response_format": {"type": "json_object"}, "messages": [{"role": "system", "content": "You are a legal analyst. Return valid JSON only."}, {"role": "user", "content": "Given this municipal code chapter and its subdivisions, suggest 3-8 specific regulatory subjects this chapter covers. Return as {\"subjects\": [{\"id\": \"snake_case_id\", \"label\": \"Human Label\", \"description\": \"one sentence\"}]}.\n\nCHAPTER 1 — GENERAL PROVISIONS\nArticles: I. Generally."}]}}
{"custom_id": "taxonomy_CH2", "method": "POST", "url": "/v1/chat/completions", "body": {"model": "gpt-4o-mini", "response_format": {"type": "json_object"}, "messages": [{"role": "system", "content": "You are a legal analyst. Return valid JSON only."}, {"role": "user", "content": "Given this municipal code chapter and its subdivisions, suggest 3-8 specific regulatory subjects this chapter covers. Return as {\"subjects\": [{\"id\": \"snake_case_id\", \"label\": \"Human Label\", \"description\": \"one sentence\"}]}.\n\nCHAPTER 2 — ADMINISTRATION\nArticles: I. In General. II. Claims. III. Elections. IV. Police Department (Div 1. General Provisions, Div 2. Criminal...). V. Public Works Department. VI. Commissions, Boards, and Committees. VII. Advisory Bodies. VIII. City Attorney. IX. Park Land and Open Space. X. City Clerk. XI. Assistant City Manager. XII. Deputy City Manager. XIII. Centralized Public Safety Systems."}]}}
{"custom_id": "taxonomy_CH36", "method": "POST", "url": "/v1/chat/completions", "body": {"model": "gpt-4o-mini", "response_format": {"type": "json_object"}, "messages": [{"role": "system", "content": "You are a legal analyst. Return valid JSON only."}, {"role": "user", "content": "Given this municipal code chapter and its subdivisions, suggest 3-8 specific regulatory subjects this chapter covers. Return as {\"subjects\": [{\"id\": \"snake_case_id\", \"label\": \"Human Label\", \"description\": \"one sentence\"}]}.\n\nCHAPTER 36 — ZONING\nArticles: I. In General. II. Use Classifications. III. General Residential Provisions. IV. Density Bonus. V. Residential Standards. VI. Industrial Zones. VII. Mixed Use. VIII. Precise Plans. IX. Special Use Standards. X. Off-Street Parking. XI. Landscaping. XII. Signs. XIII. Historic Preservation. XIV. Development Review. XV. Conditional Use Permits. XVI. Zoning Ordinance Administration."}]}}
```

**Submission:**

```python
from openai import OpenAI
client = OpenAI()

# Upload the input file
batch_input_file = client.files.create(
    file=open("taxonomy_batch.jsonl", "rb"),
    purpose="batch"
)

# Create the batch
batch = client.batches.create(
    input_file_id=batch_input_file.id,
    endpoint="/v1/chat/completions",
    completion_window="24h",
    metadata={"description": "Taxonomy bootstrap from chapter titles"}
)

print(f"Batch ID: {batch.id}")
print(f"Status: {batch.status}")
```

**Polling and retrieval:**

```python
import time

while True:
    batch = client.batches.retrieve(batch.id)
    if batch.status == "completed":
        break
    if batch.status == "failed":
        raise Exception(f"Batch failed: {batch.errors}")
    time.sleep(60)

# Download results
result_file = client.files.content(batch.output_file_id)
with open("taxonomy_results.jsonl", "w") as f:
    f.write(result_file.text)
```

After this batch completes, consolidate the per-chapter subjects into a unified taxonomy. Deduplicate overlapping subjects across chapters with a single LLM call that takes the raw list and produces a normalized vocabulary.

#### 2.2 Main Section Extraction

Generate one JSONL line per section. Each request includes the section text, container context (chapter/article/division titles), and the finalized topic taxonomy.

The extraction schema now includes all fields — regulatory actions, defined terms, topics, cross-references, savings clause detection, and ordinance history — in a single call per section.

**Extraction schema:**

```json
{
  "defined_terms": [
    {"term": "...", "definition_summary": "..."}
  ],
  "regulatory_actions": [
    {
      "action_type": "mandate|prohibit|permit|tax|exempt|define|procedural",
      "subject": "short description of what is regulated",
      "entity": "who is subject to this",
      "conditions": "under what circumstances",
      "threshold": {
        "type": "distance|fee|time|size|quantity|height|null",
        "value": null,
        "unit": null
      }
    }
  ],
  "topics": ["from controlled taxonomy"],
  "cross_references": [
    {
      "target": "exact citation as written (e.g., 'Chapter 8', 'Section 36.30.100')",
      "target_normalized": "best-effort node_id (e.g., 'PTIITHCO_CH8BU')",
      "relationship": "definitional|procedural|conditional|exemptive",
      "context": "brief description of why this section references the target"
    }
  ],
  "savings_clause": {
    "present": true,
    "text": "verbatim clause text",
    "scope": "state|federal|both"
  },
  "ordinance_history": [
    {
      "ordinance": "Ord. No. 2.22",
      "section_ref": "§ 1",
      "date": "3/8/22"
    }
  ]
}
```

**Input JSONL** (`sections_batch.jsonl`):

```jsonl
{"custom_id": "PTIITHCO_CH21MIOFSMRE_ARTVSASTFIREVE_S21.82SASTFIVE", "method": "POST", "url": "/v1/chat/completions", "body": {"model": "gpt-4o-mini", "response_format": {"type": "json_object"}, "messages": [{"role": "system", "content": "You are a legal analyst extracting structured data from municipal code sections. Return valid JSON matching the schema exactly."}, {"role": "user", "content": "Extract structured data from this municipal code section.\n\nContext: CHAPTER 21 — MISCELLANEOUS OFFENSES AND SMOKING REGULATIONS > ARTICLE V — SAFE STORAGE OF FIREARMS IN VEHICLES\n\nSection text:\nSEC. 21.82. Safe storage of firearms in vehicles.\na. No person shall leave a firearm in an unattended vehicle unless the firearm is stored:\n1. In a locked container in the locked trunk of a vehicle.\n2. For vehicles with four (4) or more wheels and lacking a trunk, in a locked container that is permanently affixed to the vehicle and underneath a seat, or covered, or otherwise outside the view of the public.\n3. For vehicles with fewer than four (4) wheels and lacking a trunk, in a locked container that is permanently affixed to the vehicle.\nb. Notwithstanding subsections a.1.—a.3., no person may place, store or leave a firearm overnight in an unattended vehicle.\nc. This section is not intended to conflict with any applicable state or federal law.\nd. This section is intended to apply to all vehicles within the City of Mountain View. However, nothing in this section shall apply to on-duty peace officers or to federal officers or military personnel who are acting within the scope of their authority and discharging their official duties.\n(Ord. No. 2.22, § 1, 3/8/22.)\n\nReturn JSON with this schema:\n{\n  \"defined_terms\": [{\"term\": \"...\", \"definition_summary\": \"...\"}],\n  \"regulatory_actions\": [{\"action_type\": \"mandate|prohibit|permit|tax|exempt|define|procedural\", \"subject\": \"what is regulated\", \"entity\": \"who is subject\", \"conditions\": \"when this applies\", \"threshold\": {\"type\": \"distance|fee|time|size|quantity|height|null\", \"value\": null, \"unit\": null}}],\n  \"topics\": [\"pick from: firearm_regulation, vehicle_use, public_safety, zoning_residential, building_permits, adu_construction, parking_requirements, business_licensing, taxation, fees_and_charges, housing_policy, rent_regulation, neighborhood_preservation, streets_sidewalks, flood_management, environmental_protection, historic_preservation, sign_regulation, subdivision, food_service, animal_control, fire_prevention, hazardous_materials, utilities, parks_recreation, code_enforcement, elections, city_administration\"],\n  \"cross_references\": [{\"target\": \"exact citation\", \"target_normalized\": \"best-effort node_id or chapter id\", \"relationship\": \"definitional|procedural|conditional|exemptive\", \"context\": \"why referenced\"}],\n  \"savings_clause\": {\"present\": true/false, \"text\": \"verbatim clause or null\", \"scope\": \"state|federal|both|null\"},\n  \"ordinance_history\": [{\"ordinance\": \"Ord. No. X\", \"section_ref\": \"§ N\", \"date\": \"M/D/YY\"}]\n}"}]}}
{"custom_id": "PTIITHCO_CH8BU_ARTIIGERE_DIV5PEPRACDWUN_S8.18.05REPR", "method": "POST", "url": "/v1/chat/completions", "body": {"model": "gpt-4o-mini", "response_format": {"type": "json_object"}, "messages": [{"role": "system", "content": "You are a legal analyst extracting structured data from municipal code sections. Return valid JSON matching the schema exactly."}, {"role": "user", "content": "Extract structured data from this municipal code section.\n\nContext: CHAPTER 8 — BUILDINGS > ARTICLE II — GENERAL > DIVISION 5 — PERMIT PROCESSING FOR ACCESSORY DWELLING UNITS\n\nSection text:\nSEC. 8.18.05. Review process.\nDevelopment of an accessory dwelling unit or a junior accessory dwelling unit, as defined in Division 10 of Chapter 36 of the city code, that meets and complies with all applicable development requirements shall be reviewed ministerially and approved or denied through the building permit process within sixty (60) days of submittal of a complete application and payment of all required permit fees as adopted in the city's master fee schedule.\na. If the permit application for an accessory dwelling unit or junior accessory dwelling unit is submitted with a permit application to create a new single-family dwelling on a lot, the chief building official, or their designee, shall not take final action on the application for the accessory dwelling unit or junior accessory dwelling unit until the application for the new single-family dwelling is approved.\nb. Occupancy of the accessory dwelling unit or junior accessory dwelling unit shall not be allowed until the chief building official, or their designee, approves occupancy of the primary dwelling.\nc. If a single-family accessory dwelling unit is proposed to be constructed to replace an existing detached garage or accessory structure, then a demolition permit for the detached garage or accessory structure must be issued at the same time as the building permit for the new accessory dwelling unit.\n(Ord. No. 9.2025, § 6(Exh. B), 9/9/25.)\n\nReturn JSON with this schema:\n{\n  \"defined_terms\": [{\"term\": \"...\", \"definition_summary\": \"...\"}],\n  \"regulatory_actions\": [{\"action_type\": \"mandate|prohibit|permit|tax|exempt|define|procedural\", \"subject\": \"what is regulated\", \"entity\": \"who is subject\", \"conditions\": \"when this applies\", \"threshold\": {\"type\": \"distance|fee|time|size|quantity|height|null\", \"value\": null, \"unit\": null}}],\n  \"topics\": [\"pick from: firearm_regulation, vehicle_use, public_safety, zoning_residential, building_permits, adu_construction, parking_requirements, business_licensing, taxation, fees_and_charges, housing_policy, rent_regulation, neighborhood_preservation, streets_sidewalks, flood_management, environmental_protection, historic_preservation, sign_regulation, subdivision, food_service, animal_control, fire_prevention, hazardous_materials, utilities, parks_recreation, code_enforcement, elections, city_administration\"],\n  \"cross_references\": [{\"target\": \"exact citation\", \"target_normalized\": \"best-effort node_id or chapter id\", \"relationship\": \"definitional|procedural|conditional|exemptive\", \"context\": \"why referenced\"}],\n  \"savings_clause\": {\"present\": true/false, \"text\": \"verbatim clause or null\", \"scope\": \"state|federal|both|null\"},\n  \"ordinance_history\": [{\"ordinance\": \"Ord. No. X\", \"section_ref\": \"§ N\", \"date\": \"M/D/YY\"}]\n}"}]}}
```

**Expected output** for SEC. 21.82 (parsed from result JSONL `choices[0].message.content`):

```json
{
  "defined_terms": [],
  "regulatory_actions": [
    {
      "action_type": "mandate",
      "subject": "firearm storage in vehicles",
      "entity": "all persons",
      "conditions": "when leaving a firearm in an unattended vehicle",
      "threshold": {"type": null, "value": null, "unit": null}
    },
    {
      "action_type": "prohibit",
      "subject": "overnight firearm storage in vehicles",
      "entity": "all persons",
      "conditions": "overnight in any unattended vehicle, regardless of storage method",
      "threshold": {"type": null, "value": null, "unit": null}
    },
    {
      "action_type": "exempt",
      "subject": "firearm storage in vehicles",
      "entity": "on-duty peace officers, federal officers, military personnel",
      "conditions": "acting within scope of authority and discharging official duties",
      "threshold": {"type": null, "value": null, "unit": null}
    }
  ],
  "topics": ["firearm_regulation", "vehicle_use", "public_safety"],
  "cross_references": [],
  "savings_clause": {
    "present": true,
    "text": "This section is not intended to conflict with any applicable state or federal law.",
    "scope": "both"
  },
  "ordinance_history": [
    {"ordinance": "Ord. No. 2.22", "section_ref": "§ 1", "date": "3/8/22"}
  ]
}
```

**Expected output** for SEC. 8.18.05:

```json
{
  "defined_terms": [],
  "regulatory_actions": [
    {
      "action_type": "procedural",
      "subject": "ADU building permit review",
      "entity": "chief building official",
      "conditions": "when application is complete and fees paid",
      "threshold": {"type": "time", "value": 60, "unit": "days"}
    },
    {
      "action_type": "prohibit",
      "subject": "ADU occupancy before primary dwelling approval",
      "entity": "property owner",
      "conditions": "occupancy not allowed until primary dwelling approved",
      "threshold": {"type": null, "value": null, "unit": null}
    },
    {
      "action_type": "mandate",
      "subject": "demolition permit for replaced structures",
      "entity": "property owner",
      "conditions": "when ADU replaces existing garage or accessory structure",
      "threshold": {"type": null, "value": null, "unit": null}
    }
  ],
  "topics": ["adu_construction", "building_permits"],
  "cross_references": [
    {
      "target": "Division 10 of Chapter 36",
      "target_normalized": "PTIITHCO_CH36ZO_ARTXVIZOAM_DIV10",
      "relationship": "definitional",
      "context": "defines accessory dwelling unit and junior accessory dwelling unit"
    }
  ],
  "savings_clause": {
    "present": false,
    "text": null,
    "scope": null
  },
  "ordinance_history": [
    {"ordinance": "Ord. No. 9.2025", "section_ref": "§ 6(Exh. B)", "date": "9/9/25"}
  ]
}
```

**Submission** follows the same pattern as Phase 2.1. For the full corpus:

```python
batch_input_file = client.files.create(
    file=open("sections_batch.jsonl", "rb"),
    purpose="batch"
)

batch = client.batches.create(
    input_file_id=batch_input_file.id,
    endpoint="/v1/chat/completions",
    completion_window="24h",
    metadata={"description": "Section extraction - 2931 sections"}
)
```

**Cost estimate:** ~2,931 requests. Average ~500 input tokens + ~350 output tokens per request (slightly higher than a narrower schema due to savings clause text, ordinance history, and richer cross-references). At gpt-4o-mini batch pricing (50% discount): approximately $0.40–0.60 total for input, $0.50–0.70 for output. Total under $1.50 for the entire corpus.

#### 2.3 Validation

After downloading results, run programmatic checks before assembling the graph:

```python
import json

valid_action_types = {"mandate", "prohibit", "permit", "tax", "exempt", "define", "procedural"}
valid_topics = {"firearm_regulation", "vehicle_use", "public_safety", ...}  # full taxonomy
valid_ref_types = {"definitional", "procedural", "conditional", "exemptive"}
all_node_ids = set(...)  # loaded from Phase 1

errors = []
for line in open("sections_results.jsonl"):
    result = json.loads(line)
    custom_id = result["custom_id"]
    content = json.loads(result["response"]["body"]["choices"][0]["message"]["content"])

    # Check action_type enum
    for action in content.get("regulatory_actions", []):
        if action["action_type"] not in valid_action_types:
            errors.append(f"{custom_id}: invalid action_type '{action['action_type']}'")

    # Check topics against taxonomy
    for topic in content.get("topics", []):
        if topic not in valid_topics:
            errors.append(f"{custom_id}: unknown topic '{topic}'")

    # Validate cross-reference targets resolve to real node_ids
    for ref in content.get("cross_references", []):
        if ref.get("target_normalized") and ref["target_normalized"] not in all_node_ids:
            errors.append(f"{custom_id}: unresolved cross-ref '{ref['target_normalized']}' (raw: '{ref['target']}')")
        if ref.get("relationship") not in valid_ref_types:
            errors.append(f"{custom_id}: invalid ref relationship '{ref.get('relationship')}'")

    # Validate savings_clause structure
    sc = content.get("savings_clause", {})
    if sc.get("present") and not sc.get("text"):
        errors.append(f"{custom_id}: savings_clause marked present but no text provided")

    # Validate ordinance_history dates parse correctly
    for oh in content.get("ordinance_history", []):
        if not oh.get("date") or not oh.get("ordinance"):
            errors.append(f"{custom_id}: incomplete ordinance_history entry")

    # Cross-check: sections containing "Chapter \d+" in raw text should have cross_references
    raw_text = load_section_text(custom_id)
    import re
    raw_refs = re.findall(r'Chapter\s+\d+|Section\s+[\d\.]+', raw_text)
    extracted_refs = [r["target"] for r in content.get("cross_references", [])]
    if len(raw_refs) > 0 and len(extracted_refs) == 0:
        errors.append(f"{custom_id}: raw text has {len(raw_refs)} apparent citations but LLM extracted 0")

print(f"Total errors: {len(errors)}")
for e in errors[:20]:
    print(e)
```

If error rate exceeds 10%, iterate on the extraction prompt and resubmit the batch. At under $1 per run, multiple iterations are inexpensive.

---

### Phase 3: Embedding-Based Similarity

This phase computes SIMILAR_TO edges between DefinedTerms using a locally-running embedding model. No API cost.

#### 3.1 Embed Definition Texts

```python
from sentence_transformers import SentenceTransformer
import numpy as np

model = SentenceTransformer("all-MiniLM-L6-v2")  # runs on CPU, ~80MB

# defined_terms: list of {"term": str, "definition_summary": str} from Phase 2
texts = [f"{dt['term']}: {dt['definition_summary']}" for dt in defined_terms]
embeddings = model.encode(texts, normalize_embeddings=True)
```

#### 3.2 Compute Pairwise Similarity

```python
# Cosine similarity matrix (since embeddings are normalized, dot product = cosine)
similarity_matrix = embeddings @ embeddings.T

# Extract pairs above threshold
threshold = 0.5
similar_pairs = []
for i in range(len(defined_terms)):
    for j in range(i + 1, len(defined_terms)):
        score = similarity_matrix[i][j]
        if score >= threshold:
            similar_pairs.append({
                "term_a": defined_terms[i]["term"],
                "term_b": defined_terms[j]["term"],
                "weight": float(score)
            })

# Each pair becomes a SIMILAR_TO edge
print(f"Found {len(similar_pairs)} similar term pairs above threshold {threshold}")
```

#### 3.3 USES_TERM Resolution

Find which sections use each defined term (beyond the defining section):

```python
uses_term_edges = []
for dt in defined_terms:
    term = dt["term"].lower()
    defining_section = dt["defining_section_id"]

    for section in all_sections:
        if section["section_id"] == defining_section:
            continue
        if term in section["full_text"].lower():
            uses_term_edges.append({
                "source": section["section_id"],
                "target": dt["term"],
                "edge_type": "USES_TERM"
            })

# Expand via SIMILAR_TO: for high-weight pairs (>0.85),
# also search for the synonym in sections
for pair in similar_pairs:
    if pair["weight"] >= 0.85:
        alt_term = pair["term_b"].lower()
        for section in all_sections:
            if alt_term in section["full_text"].lower():
                uses_term_edges.append({
                    "source": section["section_id"],
                    "target": pair["term_a"],  # link to canonical term
                    "edge_type": "USES_TERM",
                    "via_synonym": pair["term_b"]
                })
```

---

### Phase 4: Graph Assembly

Combine all extracted data into the final graph structure.

```python
import networkx as nx

G = nx.MultiDiGraph()

# 1. Add Container nodes
for container in all_containers:
    G.add_node(container["container_id"], type="Container", **container)

# 2. Add Section nodes
for section in all_sections:
    G.add_node(section["section_id"], type="Section", **section)

# 3. Add DefinedTerm nodes
for dt in defined_terms:
    G.add_node(f"term:{dt['term']}", type="DefinedTerm", **dt)

# 4. Add RegulatedSubject nodes
for subject in taxonomy:
    G.add_node(f"subject:{subject['id']}", type="RegulatedSubject", **subject)

# 5. Add RegulatedEntity nodes (derived from extraction results)
for entity in all_entities:
    G.add_node(f"entity:{entity['id']}", type="RegulatedEntity", **entity)

# 6. CONTAINS edges (from Phase 1.1)
for edge in contains_edges:
    G.add_edge(edge["parent_id"], edge["child_id"], type="CONTAINS")

# 7. REFERENCES edges (from Phase 1.2, typed in Phase 2)
for edge in references_edges:
    G.add_edge(edge["source_id"], edge["target_id"],
               type="REFERENCES", reference_type=edge["reference_type"])

# 8. DEFINES edges
for dt in defined_terms:
    G.add_edge(dt["defining_section_id"], f"term:{dt['term']}", type="DEFINES")

# 9. USES_TERM edges (from Phase 3.3)
for edge in uses_term_edges:
    G.add_edge(edge["source"], f"term:{edge['target']}", type="USES_TERM")

# 10. SIMILAR_TO edges (from Phase 3.2)
for pair in similar_pairs:
    G.add_edge(f"term:{pair['term_a']}", f"term:{pair['term_b']}",
               type="SIMILAR_TO", weight=pair["weight"])

# 11. REGULATES edges (from Phase 2 extraction)
for section_id, extraction in extraction_results.items():
    for action in extraction["regulatory_actions"]:
        subject_id = normalize_subject(action["subject"], taxonomy)
        G.add_edge(section_id, f"subject:{subject_id}",
                   type="REGULATES",
                   action_type=action["action_type"],
                   conditions=action["conditions"])

# 12. APPLIES_TO edges
for section_id, extraction in extraction_results.items():
    for action in extraction["regulatory_actions"]:
        entity_id = normalize_entity(action["entity"])
        G.add_edge(section_id, f"entity:{entity_id}",
                   type="APPLIES_TO", scope="universal")

# 13. SETS_THRESHOLD edges
for section_id, extraction in extraction_results.items():
    for action in extraction["regulatory_actions"]:
        t = action.get("threshold", {})
        if t.get("value") is not None:
            subject_id = normalize_subject(action["subject"], taxonomy)
            G.add_edge(section_id, f"subject:{subject_id}",
                       type="SETS_THRESHOLD",
                       threshold_type=t["type"],
                       value=t["value"],
                       unit=t["unit"])

# Save
nx.write_graphml(G, "mountain_view_code_graph.graphml")
print(f"Graph: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges")
```

---

## Cost Summary

| Phase | Method | Calls | Estimated Cost |
|---|---|---|---|
| 1. CONTAINS edges | Local code | 0 | $0.00 |
| 2.1 Taxonomy | Batch API (gpt-4o-mini) | 47 | < $0.01 |
| 2.2 Full section extraction | Batch API (gpt-4o-mini) | 2,931 | < $1.50 |
| 2.3 Validation | Local code (+ regex cross-check) | 0 | $0.00 |
| 3. Embeddings + similarity | Local model | 0 | $0.00 |
| 4. Graph assembly | Local code | 0 | $0.00 |
| **Total** | | **~2,978** | **< $1.50** |

Wall-clock time: Phase 1 runs in seconds. Phase 2 batch completes in 1–2 hours. Phases 3 and 4 run in under a minute. Total: approximately 2 hours, dominated by batch API processing time.

---

## Spot-Check Protocol

Before trusting the graph, manually verify a sample of 20 sections:

1. Select 10 sections at random and 10 from known complex sections (e.g., zoning, housing, firearms).
2. Read each section and independently fill out the extraction schema.
3. Compare against the LLM extraction. Check:
   - **action_type accuracy**: Is "prohibit" really a prohibition, or a conditional mandate?
   - **topic coverage**: Did it catch cross-chapter relevance?
   - **threshold extraction**: Are numeric values correct?
   - **cross-reference completeness**: Were all citations captured? Are `target_normalized` values valid node_ids?
   - **cross-reference typing**: Is `relationship` correct? (e.g., "as defined in" should be `definitional`, not `procedural`)
   - **savings clause detection**: Did it find the clause? Is the verbatim text correct? Is `scope` right?
   - **ordinance history**: Are dates and ordinance numbers parsed correctly?
4. If accuracy is below 90% on any dimension, revise the extraction prompt and resubmit the batch.
