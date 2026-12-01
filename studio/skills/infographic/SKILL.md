---
name: infographic
description: Use when generating a Studio HTML poster (html_poster) from pinned Knowledge sources. Build one self-contained HTML page. Do not export PNG or PDF, and do not call a renderer, Chrome, or shell.
---

# Infographic (Studio)

Build text-dense infographics as real HTML/CSS instead of AI-generated images, so every label stays editable, selectable, and factually exact. The artifact is one self-contained HTML page. Studio stores and previews that HTML; do not export PNG or PDF.

## When to use

The user asked for an infographic, poster, one-pager, knowledge card, or visual explainer from pinned Knowledge sources.

Do not use this skill for slide decks, interactive dashboards, or decorative illustration art. The ComfyUI PNG infographic worker is a separate pipeline; this skill is only for `html_poster`.

## Workflow

### Step 1 — Extract and classify the pack

List the source facts verbatim before designing. The source is the pinned Knowledge pack in the user message, not a free-standing brief. Separate facts into content blocks (definition, mechanism, scale/threshold, list of cases, decision rule, summary). Preserve the source's exact terminology even when it seems inconsistent; add a small clarifying footnote rather than silently rewording. Mark any statement that is an inference rather than a stated fact, and surface that inference on the poster.

### Step 2 — Route each block to a visual form

Choose the form from the meaning of the block, not from a single default template. Consult the Design and Rendering Reference that follows this skill for the full routing table, anti-patterns, fidelity rules, and HTML checklist. Core rules:

- Sequence or cause and effect → horizontal flowchart with numbered steps.
- Hierarchy or containment → nested structural containers.
- Intuition or cross-section → spatial illustrative metaphor.
- Cycle or staged process → HTML stepper; never draw it as a ring.
- Numeric comparison → HTML/CSS bars, tables, or proportional columns; never Chart.js or any chart library.
- Ordered scale or threshold → gradient bar with a labelled marker.
- Database schema → nested HTML structure or a table; never mermaid or any diagram library.
- Repeated cases with attributes → table with status pills.
- Binary condition with two outcomes → decision branch with labelled connectors.

Never reduce every topic to two rows of rounded boxes joined by arrows. Place prose between multiple distinct visuals. Prefer HTML widgets for dense or operable content.

### Step 3 — Build the HTML

Start from the skeleton returned with this skill (copy it, replace every `REPLACE:` string, delete unused blocks). Do not invent a second template. Match the light theme (light surfaces, dark text). Keep all CSS inline in one file, use CSS variables for the palette, and avoid remote fonts, CDNs, or images. Set poster width to 1080px, add `@media print` with `@page{margin:0}` and `break-inside:avoid` on sections, and keep a short "In short" summary plus a source footer.

## HTML rules

- One file: inline CSS only. No remote fonts, no CDN, no Chart.js, no mermaid, no external images or scripts. The page CSP blocks them.
- Width 1080px with `max-width:100%`. Light surfaces, dark text. CSS variables for the palette (one accent plus green/red/amber).
- Put `@page{margin:0}` in print CSS and do not set `@page size`.
- Decision-branch connector columns at least 88px wide.
- Threshold markers: `left:<percent>%; transform:translateX(-50%)`; keep the label inside the bar.
- Keep a source footer. If none is given, write `Source: supplied brief`.
- Include a short "In short" summary.

## What not to do

Do not call any renderer, Chrome, Edge, Node, or shell. Do not run a poster renderer script. Do not export or attach a PNG or PDF. Return the self-contained HTML document as the artifact.

## Resources

- The skeleton HTML is supplied in the user message (copied from `assets/poster-template.html`).
- The Design and Rendering Reference that follows this skill covers visual-form routing, content-fidelity rules, and the HTML constraints checklist.
