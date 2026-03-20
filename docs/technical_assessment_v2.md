# LEGISLAIDE
## Technical Assessment
### Municipal Code Compliance Detection

# Overview

Legislaide builds AI-powered compliance solutions for local governments. A core challenge we solve is detecting when a city's municipal code conflicts with, or fails to comply with, state legislation.
This assessment is designed to evaluate how you think through and build solutions for this kind of problem. It has three parts, each testing a different skill set. Please read through the entire assessment before starting.
# The Problem

When a state passes a new bill or updates existing law, cities across the state may need to update their municipal codes to stay in compliance. Today, this process is largely manual and error-prone. Violations get missed, and cities face legal and operational risk as a result.
# Materials Provided

You will receive:
- Mountain View municipal code in spreadsheet format
- A set of recent California state bills, some of which create known conflicts with the municipal code and some of which do not.
- AB 130
- AB 507
- SB 543
- SB 340
- AB 1078
- SB 707
- SB 634
- AB 462

# Assessment Structure

This assessment has three parts. Each part is weighted and evaluated independently:

| Part | Focus | What We Evaluate |
| --- | --- | --- |
| I. Code Exercise | Build a working prototype | Code quality, structure, engineering habits |
| II. Domain Analysis | Manually annotate a bill against the municipal code | Regulatory reasoning, domain understanding |

# Part I: Code Exercise

**Goal: Write working code from scratch that parses the provided data and identifies potential conflicts between the Mountain View municipal code and a single bill of your choice from the provided set.**

## Requirements

- Parse the Mountain View spreadsheet into a structured format your code can work with.
- Choose one bill from the provided set and process it programmatically.
- Implement a matching/comparison mechanism that identifies which sections of the municipal code are potentially affected by or in conflict with the bill.
- Output a structured report (JSON, CSV, or formatted text) listing potential conflicts with references to both the bill and the relevant municipal code sections.
## What We're Evaluating

We are not looking for a perfect conflict detector. We want to see how you write code when starting from a blank page:
- Project structure and organization
- Naming conventions and readability
- Error handling and edge cases
- Documentation (README, inline comments where appropriate)
- Whether you write tests
- Thoughtful use of dependencies and tooling
## Guidelines

- Use any programming language you prefer.
- You may use LLM APIs (OpenAI, Anthropic, etc.) as part of your solution if you choose, but explain your reasoning for when and why you call them versus handling something deterministically.
- Include a README with setup instructions so we can run your code.
- Submit as a GitHub repo (private is fine, add access for reviewers we specify) or a zip file.
# Part II: Domain Analysis

**Goal: Demonstrate that you can read, interpret, and reason about the regulatory content itself, not just process it technically.**

## Requirements

Select one bill from the provided set (it can be the same one you used in Part I, or a different one). For that bill:
- Summarize what the bill requires in your own words. What obligations does it place on cities? What changes to local policy or code does it mandate or imply?
- Manually identify which specific sections of the Mountain View municipal code are affected. For each, explain why that section is relevant and whether it conflicts, partially complies, or is fully compliant.
- Flag any ambiguities where you think the bill's language is open to interpretation, or where a conflict depends on how a city implements the requirement.
## What We're Evaluating

- Can you read and interpret legislative text accurately?
- Do you understand the relationship between state law and municipal code?
- Can you spot nuance and ambiguity rather than treating compliance as purely binary?
- How clearly do you communicate regulatory findings to a non-legal audience?
## Format

1-2 pages, written in plain language. A table or structured list mapping bill provisions to municipal code sections is encouraged.

# Deliverables Summary

| Part | Deliverable | Format |
| --- | --- | --- |
| I. Code Exercise | Working codebase with README, structured conflict output | GitHub repo or zip file |
| II. Domain Analysis | Manual bill annotation with mapped municipal code sections | PDF or Google Doc, 1-2 pages |

# General Guidelines

- There is no single right answer. We are evaluating your ability to reason through a complex, ambiguous problem and make thoughtful decisions.
- Quality matters more than completeness. A well-structured partial solution tells us more than a rushed complete one.
- If you make assumptions, state them clearly. If you hit ambiguity, document how you resolved it.
- We expect this assessment to take roughly 6-8 hours of focused work across all three parts.
# Timeline

Please return all deliverables within 2-3 business days of receiving this assessment.

Legislaide Incorporated | Confidential
