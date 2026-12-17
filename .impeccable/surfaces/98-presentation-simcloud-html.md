---
version: 1
slug: "98-presentation-simcloud-html"
primary_target: "98-PRESENTATION/SIMCLOUD.html"
related_targets: []
---

# SimCloud final presentation (98-PRESENTATION/SIMCLOUD.html)

Scope: a self-contained HTML slide deck for the SJK005 seminar. Mode: Read (the audience understands a system by following one use case). Language: English. Speakers in order: Miquel (login and user management), Lucía (console), Guillem (image, orchestrator, Selkies, Zenoh), Jorge (robotics environment, preinstalled stacks, onboarding, distributed training), Matteo (geoinformatics example). Ends announcing the live demo.

Audience: classmates and teacher in a classroom with a projector. Little text, diagrams that draw themselves, one data packet that travels the real path of the information.

Constraints: real facts only (report numbers, real screenshots in /home/jorge/SimCloud_Report_LaTeX/figures). User confirmed MoveIt 2, Nav2 and PlotJuggler will be in the robotics image before presenting.

## Direction contract

THESIS: one use case, told as the path of a single request. Every slide is the same architecture drawn a little further; the category default of one slide per member with bullet lists is refused.
OWN-WORLD: the clean standard, played straight (user chose the canon). White ground, near-black ink, one blue accent reserved for "the user's data right now", green only for a healthy state. Archivo for everything, JetBrains Mono only for code, ids and measured numbers. Thin 1.5px box diagrams with square corners.
STORY: the visitor sees a login, follows the credentials to a JWT, sees the console, follows "Launch" through the orchestrator to a container, sees what the robotics and geo images hold, and is ready for the demo.
FIRST VIEWPORT: a browser window centered at 70% width with the address bar typing simcloud's URL; title "SimCloud" left above it at display size; speaker rail along the bottom.
FORM: canon (standard clean deck), seed 51d2c59b, user picked the standing exit.
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
