---
name: SimCloud seminar deck
description: The clean standard, played straight. One architecture drawn a little further on every slide, on a 1920x1080 white stage.
colors:
  canvas: "#FFFFFF"
  mist: "#F3F5F7"
  fog: "#E8ECF0"
  hairline: "#D3D9DF"
  rule: "#B7C0C9"
  surround: "#E9EDF1"
  ink: "#121A23"
  ink-soft: "#3B4652"
  ink-quiet: "#62707D"
  signal: "#0E93B4"
  signal-ink: "#0A6C86"
  signal-wash: "#E3F3F8"
  signal-line: "#7CC6D9"
  healthy: "#14956B"
  healthy-wash: "#E2F4EC"
  refused: "#C43D1C"
  refused-wash: "#FBE9E4"
typography:
  display:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "136px"
    fontWeight: 700
    lineHeight: 0.92
    letterSpacing: "-0.04em"
  headline:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "64px"
    fontWeight: 700
    lineHeight: 1.04
    letterSpacing: "-0.025em"
  tagline:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "42px"
    fontWeight: 400
    lineHeight: 1.25
    letterSpacing: "-0.015em"
  lede:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "30px"
    fontWeight: 400
    lineHeight: 1.4
  title:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "30px"
    fontWeight: 700
    letterSpacing: "-0.015em"
  body:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "27px"
    fontWeight: 400
    lineHeight: 1.35
  node-label:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "25px"
    fontWeight: 600
    letterSpacing: "-0.01em"
  caption:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "20px"
    fontWeight: 500
  zone-label:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "17px"
    fontWeight: 600
    letterSpacing: "0.04em"
  mono-label:
    fontFamily: "JetBrains Mono, ui-monospace, monospace"
    fontSize: "19px"
    fontWeight: 500
    letterSpacing: "-0.01em"
  numeral:
    fontFamily: "JetBrains Mono, ui-monospace, monospace"
    fontSize: "120px"
    fontWeight: 600
    letterSpacing: "-0.05em"
rounded:
  chip: "6px"
  node: "8px"
  control: "10px"
  frame: "14px"
  column: "16px"
  pill: "999px"
spacing:
  slide-x: "120px"
  slide-top: "92px"
  rail: "78px"
  gap-sm: "18px"
  gap-md: "30px"
  gap-lg: "40px"
components:
  node:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
    typography: "{typography.node-label}"
    rounded: "{rounded.node}"
  node-ours:
    backgroundColor: "{colors.signal-wash}"
    textColor: "{colors.ink}"
    rounded: "{rounded.node}"
  node-highlight:
    backgroundColor: "{colors.signal-wash}"
    textColor: "{colors.ink}"
    rounded: "{rounded.node}"
  node-dark:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.canvas}"
    rounded: "{rounded.node}"
  pill:
    backgroundColor: "{colors.mist}"
    textColor: "{colors.ink-soft}"
    rounded: "{rounded.pill}"
    padding: "10px 18px"
  pill-signal:
    backgroundColor: "{colors.signal-wash}"
    textColor: "{colors.signal-ink}"
    rounded: "{rounded.pill}"
    padding: "10px 18px"
  pill-healthy:
    backgroundColor: "{colors.healthy-wash}"
    textColor: "{colors.healthy}"
    rounded: "{rounded.pill}"
    padding: "10px 18px"
  tile:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink-soft}"
    rounded: "{rounded.frame}"
    padding: "24px 26px"
  layer:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    height: "84px"
    padding: "0 28px"
  layer-signal:
    backgroundColor: "{colors.signal-wash}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    height: "84px"
  layer-hardening:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.canvas}"
    rounded: "{rounded.control}"
    height: "84px"
  chip:
    backgroundColor: "{colors.mist}"
    textColor: "{colors.ink-soft}"
    typography: "{typography.mono-label}"
    rounded: "{rounded.chip}"
    padding: "5px 10px"
  packet-label:
    backgroundColor: "{colors.signal-ink}"
    textColor: "{colors.canvas}"
    rounded: "{rounded.chip}"
    height: "28px"
  browser-frame:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink-soft}"
    rounded: "{rounded.frame}"
  rail-step:
    textColor: "{colors.ink-quiet}"
    height: "{spacing.rail}"
  rail-step-now:
    textColor: "{colors.ink}"
---

# Design System: SimCloud seminar deck

Scope: this system covers only the final seminar presentation (`98-PRESENTATION/simcloud/template.html`, built to `98-PRESENTATION/SIMCLOUD.html`). The React cloud console, the PoC web page and the other decks keep their own looks and are not described here.

## Overview

**Creative North Star: "The Same Drawing, A Little Further"**

The deck is one architecture diagram that keeps growing. Every slide sits on the same white 1920x1080 stage, with the same 120px side margins, the same headline position, and a speaker rail along the bottom edge. Change comes from drawing a little more of the system, never from a new layout or a new mood. The look is the standard clean deck, played straight: white ground, near-black ink, one teal-blue signal, thin grey boxes, and type that does the hierarchy alone.

Density is low and projector-first. A slide carries one headline, at most one supporting line, and one visual (a diagram, a browser frame, a layer stack or a tile grid). Diagrams draw themselves in fragments: edges stroke in, nodes fade up, and a single round packet travels the real path of the data. Measured numbers and identifiers are set in JetBrains Mono, so anything mono on screen reads as "this is real and exact".

Colour carries meaning, not decoration. Grey is infrastructure that exists. The teal-blue wash marks the parts the team built, and the solid teal marks what is moving or happening now. Green means a check passed. Red-orange means refused or blocked.

**Key Characteristics:**
- One white 1920x1080 stage, scaled to fit, sitting on a pale grey surround.
- Archivo for everything; JetBrains Mono only for code, ids, protocol labels and measured numbers.
- Thin 1.5px grey boxes with gently rounded corners (8px) for diagram nodes.
- One accent hue (teal-blue) with a strict meaning; green and red-orange only as status.
- Fragment-by-fragment reveal with one soft-landing ease; nothing bounces.
- A six-stage speaker rail always present at the bottom, filling in teal as the talk advances.

## Colors

A cool, near-neutral grey ramp on white, with one teal-blue accent family and two status families.

### Primary
- **Signal Teal** (signal): the moving packet, the highlighted node's 3px stroke, accent edges, bar fills and the learning curve, the rail's progress line, the typing caret, numbered callout rings. It always means "this is happening now".
- **Deep Signal Teal** (signal-ink): text-weight version of the accent. Accent edge labels, big measured numerals (15 s), YAML keys, the packet's label tag, text inside signal pills.
- **Signal Wash** (signal-wash): fill of the nodes the team built ("ours"), of the highlighted node, of the selected console nav item, and of accent layers and chips.
- **Signal Line** (signal-line): the 1.5px stroke that goes with Signal Wash on "ours" nodes, accent layers and the good comparison column.

### Secondary
- **Healthy Green** (healthy) with **Healthy Wash** (healthy-wash): passed checks only. Notes on a lifeline ("fits? → place it"), the green packet, "stateless" pills, output chips, the 90% success result box, the JWT signature part.

### Tertiary
- **Refused Red** (refused) with **Refused Wash** (refused-wash): rejected paths. Red edges and arrowheads into the egress firewall, the red packet, cross marks, the "It works on my machine" warning item, the live-demo pulse dot.

### Neutral
- **Canvas** (canvas): the slide ground and the default node fill.
- **Mist** (mist): user-side nodes, browser bar, neutral pills and chips, layer-stack base, YAML panel, empty bar tracks.
- **Fog** (fog): the rail's unfilled track and chart grid lines.
- **Hairline** (hairline): tile, column and browser borders; sequence lifelines.
- **Rule** (rule): the 1.5px stroke of default diagram nodes, layers, dashed zones, chart axes, browser dots.
- **Surround** (surround): the page behind the scaled stage; never used inside a slide.
- **Ink** (ink): headlines, node titles, active rail step, dark nodes and the hardening layer fill.
- **Ink Soft** (ink-soft): lede, callout and tile body text, edge labels.
- **Ink Quiet** (ink-quiet): subtitles, captions, small notes, default edges and arrowheads, inactive rail steps.

### Named Rules
**The Signal Means Now Rule.** Solid teal is spent only on what is moving, selected or in progress at this moment. The teal wash marks what the team built. Neither is used as decoration or as a background tint for a whole slide.

**The Status Is Not Branding Rule.** Green appears only where a check passed or a result was reached; red-orange only where something is refused or blocked. Never use either to add variety.

## Typography

**Display Font:** Archivo (with system-ui, sans-serif), embedded in the built file by `build.py`.
**Label/Mono Font:** JetBrains Mono (with ui-monospace, monospace).

**Character:** One sturdy grotesque in bold, tightly tracked for headlines and regular for prose, so the hierarchy comes from size and weight alone. Mono is a truth marker: protocol labels, paths, ids, YAML and measured numbers.

All sizes are stage pixels on the fixed 1920x1080 canvas, not viewport units.

### Hierarchy
- **Display** (display): the two bookend slides only (title "SimCloud", "Live demo"; the closing slide bumps it to 150px).
- **Headline** (headline): one per slide, top-left at the 120px margin, max 30ch, balanced wrap.
- **Tagline** (tagline): the single line under a display title, max 16 to 22ch.
- **Lede** (lede): one optional supporting sentence under a headline, max 44ch, Ink Soft.
- **Title** (title): tile headings (30px) and comparison-column headings (34px).
- **Body** (body): numbered callouts beside a visual (27px, 1.35) and tile text (500 weight, 25px).
- **Node label** (node-label): the title inside a diagram box; its subtitle is 500 weight at 19px in Ink Quiet.
- **Caption** (caption): chart labels and diagram captions in Ink Quiet; the general small note is 22px.
- **Zone label** (zone-label): uppercase, tracked label naming a dashed trust zone inside a diagram (for example "simcloud-api", "session k"). Diagram-internal only.
- **Mono label** (mono-label): edge labels on arrows, haloed with a 9px canvas-coloured stroke so they sit cleanly over lines. Chips use 16px.
- **Numeral** (numeral): one hero measured number per slide (15 s), in Deep Signal Teal, with a 30px unit in Ink Quiet.

### Named Rules
**The Mono Is Evidence Rule.** If it is a measured number, a path, an id, an HTTP verb or a config key, it is mono. If it is a sentence, it is Archivo. Never set prose in mono for flavour.

## Layout

A fixed 1920x1080 stage, centred and scaled to the window. Slides are padded 92px from the top and 120px left and right; the speaker rail occupies the bottom 78px, so usable content ends around y = 920. Headlines sit at the top-left on every slide.

Recurring splits: a left text column (callouts or a nav list) from x = 120 to about 680, and a visual from x = 760 to 1800 (1040px wide). Full-width diagrams use the whole stage inside the margins. Tile grids use an 18px gap; callouts stack with a 30px gap; the two-column comparison uses a 40px gap. A footer row of pills sits 118px above the stage bottom, just over the rail.

The rail divides into six equal stages (Log in, Console, Session, Robotics, Geo, Demo) with an 8px gap; a page counter in mono sits at the right margin.

## Elevation & Depth

Flat by default. Diagrams, tiles, layers and pills have no shadows; depth comes from tonal steps (Canvas, Mist, Fog) and 1.5px strokes. Shadows exist only on things that imitate a physical window: the stage itself and the browser frame.

### Shadow Vocabulary
- **Stage lift** (`box-shadow: 0 14px 36px -24px rgba(18,26,35,.3)`): the 1920x1080 stage over the surround.
- **Window lift** (`box-shadow: 0 18px 36px -24px rgba(18,26,35,.35), 0 2px 6px rgba(18,26,35,.06)`): browser frames that hold real screenshots or the login rendition.

### Named Rules
**The Only Windows Float Rule.** A shadow means "this is a window onto real software". Diagram boxes, tiles and cards stay flat.

## Shapes

Gently rounded rectangles throughout, scaled by size: 6px for chips and packet tags, 8px for diagram nodes and small notes, 10px for layers and inputs, 14px for tiles, browser frames, dashed zones and the YAML panel, 16px for the comparison columns, and full pill rounding for status pills and resource chips. Numbered markers are circles. Strokes are 1.5px for boxes and borders, 2px for edges, 3px for the highlighted node and the packet's white ring.

Edges are orthogonal polylines with round joins and small filled triangular arrowheads coloured to match the edge (grey, teal or red). Dashed lines have fixed meanings: 7/7 dashes for optional or return paths, 3/7 dots for sequence lifelines, 2/6 dots for trust zones.

## Components

### Diagram node
Thin, calm and labelled: the basic building block of every architecture slide.
- **Shape:** rectangle, 8px corners, 1.5px Rule stroke on Canvas.
- **Variants:** *ours* (Signal Wash fill, Signal Line stroke) for components the team built; *user* (Mist fill) for the user's machine or browser; *dark* (Ink fill, white title, #B9C3CC subtitle) for the one element that must read as a hard boundary.
- **Highlight:** the active node switches to a 3px Signal Teal stroke on Signal Wash; inactive nodes can dim to 28% opacity.
- **Text:** centred title (node label) with an optional subtitle line.

### Packet
The single travelling data packet, the deck's signature.
- A Signal Teal circle with a 3px white ring that moves along an edge, optionally carrying a mono label tag (Deep Signal Teal, 6px corners, white 15px mono text).
- Green variant when the packet is accepted; red variant when refused.

### Edges and notes
- Default edges are 2px Ink Quiet; accent edges are Signal Teal; refused edges are Refused Red. Edges draw in over 1s.
- Lifeline notes are small Healthy Wash boxes with a green stroke and 17px green mono text.

### Pills
- **Style:** fully rounded, 10px by 18px padding, 22px Archivo text.
- **Variants:** neutral (Mist / Ink Soft), signal (Signal Wash / Deep Signal Teal), healthy (Healthy Wash / Healthy Green), refused (Refused Wash / Refused Red). Used in the footer row to state one takeaway each.

### Chips
- 16px mono text, 6px corners, 5px by 10px padding. Neutral by default; *in* chips use the signal pair, *out* chips use the healthy pair.

### Tiles / Containers
- **Corner Style:** 14px (tiles), 16px (comparison columns).
- **Background:** Canvas; the "good" comparison column fades from Signal Wash to white at 55% with a Signal Line border.
- **Shadow Strategy:** none (see Elevation).
- **Border:** 1.5px Hairline.
- **Internal Padding:** 24px by 26px (tiles), 34px by 38px (columns).

### Layer stack
An image drawn as stacked layers, bottom-up.
- 84px rows, 10px corners, 1.5px Rule border, 27px semibold label with a 19px Ink Quiet note on the right.
- *base* layer on Mist, *accent* layers on Signal Wash, the hardening layer in Ink with white text. New layers drop in from 40px above.

### Browser frame
The window that holds real console screenshots or the login rendition.
- 14px corners, 1.5px Rule border, Window lift shadow. A 52px Mist bar with three grey dots and a mono URL field (8px corners, Hairline border), optionally typing with a teal caret.
- Shares the `browser` view-transition name across slides so the window glides between positions.

### Numbered callouts
- A 44px circle with a 2px Signal Teal ring and a bold Deep Signal Teal digit, beside 27px body text with bold Ink key words. Stacked with a 30px gap in the left column.

### Speaker rail
- Six equal steps along the bottom, each with a 3px Fog track and a Signal Teal progress fill that grows with the slide position. Step name 19px semibold, speaker name 15px. Current step in Ink, finished steps in Ink Soft, upcoming steps in Ink Quiet.

### Motion
- One ease for everything: `cubic-bezier(.16,1,.3,1)`. Entry elements rise 18px and fade in over 0.8s, staggered 110ms. Fragments fade in over 0.6s and settle from 14px. Slides cross with a short horizontal slide-and-fade (0.5s out, 0.6s in, reversed when going back). Reduced motion disables all of it.

## Do's and Don'ts

### Do:
- **Do** keep every slide on the same stage: headline at top-left, 120px side margins, rail at the bottom.
- **Do** draw the next slide as the previous diagram extended, reusing node positions and names.
- **Do** spend solid Signal Teal only on what is moving or selected now, and Signal Wash only on the parts the team built.
- **Do** set every measured number, id, path and protocol label in JetBrains Mono.
- **Do** keep diagram boxes at a 1.5px stroke and 8px corners, flat, with centred labels.
- **Do** reveal by fragments with the single soft-landing ease, and honour reduced motion.

### Don't:
- **Don't** use green or red-orange for anything except a passed check or a refusal.
- **Don't** add shadows to diagram nodes, tiles, layers or pills; only browser frames and the stage float.
- **Don't** add a second accent hue to the system; the indigo gradient on the login button and the desktop app icon belongs to the console rendition, not to the deck.
- **Don't** place content below y = 920 or inside the 120px side margins; the rail and the margins are reserved.
- **Don't** set prose in mono or numbers in Archivo when they are measured values.
