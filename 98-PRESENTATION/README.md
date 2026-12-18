# Seminar presentation

`PRESENTACION.html` is the complete presentation in a single file: open it with a double click, no connection needed.
Navigation: ← → to change slides, F for full screen, Q for quality.

## Speakers

| Speaker | Slides |
|---|---|
| Lucía | 1–7 · title, roadmap and NVIDIA cloud infrastructure |
| Matteo | 8–14 · Isaac Sim, Isaac Lab, Launchable, Cosmos |
| Miquel | 15–18 and 20 · alternatives and conclusions |
| Guillem and Jorge | 19 and 21 · live demo and questions |

## Editing

Only `src/template.html` is edited, and the presentation is regenerated with:

```bash
python3 src/build.py
```

`PRESENTACION.html` is generated: do not edit it by hand. The screenshots in `src/img/` (from the NVIDIA Isaac Sim and Isaac Lab documentation) are embedded at build time.

## SimCloud presentation (final project)

`SIMCLOUD.html` is the presentation of the SimCloud project, also a single self-contained file. It follows one use case, from opening the web page to the live demo, and shows the path of the data at each step.
Navigation: → / space / click to advance (each slide builds in steps), ← to go back, F for full screen.

| Speaker | Slides |
|---|---|
| Miquel | 1–5 · opening, log in, where the password goes, JWT, each user sees only their own |
| Lucía | 6–8 · the console, how it connects, launching an environment |
| Guillem | 9–15 · launch sequence, admission, session image, desktop link, video, Zenoh, monitoring (Grafana) |
| Jorge | 16–21 · day one, preinstalled stacks, worlds, same image for everyone, training |
| Matteo | 22–23 · geo-desktop and its four spaces |
| All | 24–25 · the whole path and the live demo |

Only `simcloud/template.html` is edited; regenerate with `python3 simcloud/build.py`. The screenshots in `simcloud/img/` come from the report (the `grafana-*` ones from the real server), and the learning curve is read from `92-CLOUD-CONSOLE/src/demo.js`.
- `GUION.md`: speaker script, slide by slide, with the arrow presses.
