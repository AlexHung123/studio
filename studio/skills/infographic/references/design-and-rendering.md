# Design and Rendering Reference

Detailed rules for the Studio HTML poster skill. Use this when designing the layout. Do not call any renderer, Chrome, or shell, and do not export PNG or PDF.

## 1. Visual-form routing

Pick the shape from the meaning of each content block. Do not apply one template to every block.

| Content type | Form |
|---|---|
| Sequence / cause and effect | Horizontal flowchart with numbered steps and arrows |
| Hierarchy / containment | Structural nested containers, not a flat list |
| Intuition / cross-section | Illustrative spatial metaphor |
| Cycle / staged process | HTML stepper — **never a ring or circular diagram** |
| Numeric comparison across categories | HTML/CSS bars, tables, or proportional columns — **never Chart.js or any chart library** |
| Ordered scale with a threshold | Gradient bar with a labelled marker at the correct percentage |
| DB schema | Nested HTML structure or a table — **never mermaid or any diagram library** |
| Repeated cases with attributes | Table plus status pills |
| Binary condition with two outcomes | Decision branch with explicit TRUE/FALSE connector labels |
| Definition + old/new contrast | Text card plus two-row contrast pair |
| Final recap | Single bordered "In short" paragraph |

### Anti-patterns

- Rendering every topic as two rows of rounded boxes joined by arrows.
- Stacking several diagrams back-to-back without prose between them.
- Drawing staged or cyclical processes as a circle.
- Cramming dense or operable content into a narrow fixed-width SVG; prefer HTML widgets.
- Loading Chart.js, mermaid, a CDN, remote fonts, or any external script or image. The page CSP blocks them.
- Calling a renderer, Chrome, or shell, or trying to emit a PNG or PDF.

## 2. Content fidelity

- Copy exact terminology, product names, thresholds, and code identifiers from the pinned Knowledge pack. Never "improve" a number or a label silently.
- When source wording appears contradictory, keep it and add a small clarifying footnote that explains the reading. Do not rewrite the source into a cleaner but different claim.
- Separate stated facts from inferences. Mark inferences on the poster (e.g. "Detection is a load-success check, not a location lookup").
- Keep a source footer line. If no source is given, write "Source: supplied brief".
- Put the decisive number or rule in the hero meta chips and in the summary.

## 3. HTML constraints checklist

- One self-contained `.html` file: inline CSS, no remote fonts, no CDN, no Chart.js, no mermaid, no external images or scripts.
- Match the light theme: light surfaces, dark text, and explicitly set fills on every shape (no colour-class fallbacks).
- Poster width 1080px with `max-width:100%`; body padding supplies the margin.
- Use CSS custom properties for the palette. Keep one accent colour plus semantic green/red/amber.
- Print CSS must contain `@page{margin:0}` and **no `@page size` override**. Add `break-inside:avoid` on sections. Remove box-shadow and border-radius in print.
- Decision-branch connector columns must be at least 88px wide; at 46px the TRUE/FALSE labels overflow onto neighbouring cards.
- Threshold markers on a gradient bar: position with `left:<percent>%`, `transform:translateX(-50%)`, and keep the label inside the bar so it cannot cover the scale labels above it.
- Add `@media (max-width:820px)` stacking so the HTML stays usable on a narrow screen.

## 4. Checks before returning the artifact

- Review the HTML for clipped text at card edges, overflowing connector labels, a threshold marker covering tick labels, a visible summary and footer, and no large empty band at the bottom.
- Confirm the HTML is the only artifact. Do not emit renderer scripts or binary exports.
- Inferences must be marked on the poster.
