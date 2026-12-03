---
name: diagram-design
description: Create clear, branded architecture diagrams, flowcharts, sequences, state machines, data models, timelines, swimlanes, charts, Gantt plans, dependency graphs, and other technical or editorial diagrams as self-contained HTML/SVG. Use when users ask to design, generate, explain, or redraw a diagram, system architecture, data flow, process, or chart.
---

# Diagram Design for IPX

Create a standalone `.html` file containing inline SVG. Keep it easy to open locally, screenshot, print, and share. Prefer a useful diagram over an elaborate one.

## Choose the right form

- Components and connections at one point in time → architecture.
- Decisions and branches → flowchart.
- Time-ordered messages between actors → sequence diagram.
- States, transitions, guards, and outcomes → state machine.
- Tables, fields, and relations → ER/data model.
- Ownership across process stages → swimlane.
- Events along time → timeline; tasks with duration/dependency → Gantt or schedule network.
- Hierarchy → tree or organization chart; dependencies with cycles/fan-in → dependency graph.
- Quantitative data → choose the simplest fitting bar, line, scatter, heatmap, waterfall, radar, quadrant, Sankey, or unit-grid chart.
- Before/after structural change → paired architecture views plus a concise change list.
- If a paragraph, list, or small table explains it better, use that instead.

## Visual rules

- Begin with the audience, purpose, and one-sentence takeaway. Keep one diagram focused on one question.
- Prefer 4–9 meaningful nodes and no more than 12 connectors. Split larger systems into overview and detail views.
- Merge elements that always belong together; remove redundant labels and connectors.
- Use a restrained light background, dark readable text, muted borders, and one accent color for the key path or focal item. Avoid glow, gradients, shadows, decorative icons, and generic card grids.
- Use consistent spacing, readable labels, clear hierarchy, and arrowheads that show direction. Draw connectors behind nodes; route them orthogonally and avoid crossings, overlaps, and ambiguous attachment points.
- Make legends explain only encodings actually used. Give the SVG a descriptive `<title>` and `<desc>`, and ensure the content fits inside its `viewBox`.
- Keep diagram output self-contained: inline SVG and CSS, no remote scripts, fonts, image assets, or runtime dependencies. Use a local horizontal scroll wrapper for wide diagrams and include print-friendly styling.
- For Chinese labels, use a CJK-capable system font stack and leave extra room for text; never force Chinese text into a monospace font.

## IPX brand profile

Read `assets/ipx-brand.json` before generating a diagram and use it as the source of truth for typography, palette, node geometry and size limits. Do not invent a new palette per diagram.

- Use the `semantic` colors for architecture layers: `client`, `api`, `worker`, `storage`, `external`; use `risk` and `approval` for risk and approval states.
- Keep the background light (`background`), text dark (`text`), borders muted (`border`), and reserve `accent` for the focal path.
- Respect `limits.max_nodes` (9) and `limits.max_connectors` (12). Split larger systems into an overview plus detail views instead of shrinking text.
- Use the `sans` stack for labels, including CJK text; never force Chinese labels into `mono`.
- Inline all SVG and CSS. No remote fonts, scripts, images or stylesheets.

## Validate before publishing

Generate the HTML, then run:

```bash
python3 scripts/validate_diagram_html.py <diagram>.html
```

Only publish an artifact after the validator reports zero errors. The validator rejects scripts, iframes, external `src`/`href`, event-handler attributes, `javascript:` links and external CSS `url()`. Warnings for missing `<svg>`/`<title>`/`<desc>` should be fixed before delivery.

A generated diagram is not a visual check. Never claim the HTML was rendered or looked correct unless it was actually opened and inspected.

## Existing diagram imports

When asked to redraw a Mermaid, PlantUML, draw.io, or Excalidraw diagram, preserve its meaning and report any omitted details. Do not copy a poor automatic layout as the final design. If the source file is available, inspect it first and make fidelity assumptions explicit.

## Working in IPX

- Save generated diagrams in the user's requested workspace, with a descriptive filename. Do not overwrite an existing diagram unless asked.
- Before creating multiple deliverables or making a large architectural claim, state a concise plan and assumptions. For a straightforward one-off diagram, proceed directly.
- For architecture diagrams based on this repository, inspect the relevant code/configuration and distinguish observed components from inferred relationships.
- Never claim to have rendered or visually checked the HTML unless that was actually done.

## Attribution and upstream capabilities

This is an IPX-adapted, compact version of [Diagram Design](https://github.com/cathrynlavery/diagram-design), which provides a broader collection of visual types, detailed type references, importers, templates, and validation/export scripts. The full upstream plugin is not vendored in this compact IPX skill. Its native host installation and update instructions are at the upstream README. Upstream license: MIT; copyright Cathryn Lavery (2025). See `UPSTREAM.md` and `LICENSE` in this directory.
