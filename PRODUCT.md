# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- Students and teachers of the SJK005 Cloud Computing course (UJI) who watch the seminar presentation, and the five team members who present it (Miquel, Lucía, Guillem, Jorge, Matteo).
- End users of SimCloud: robotics and geoinformatics people (students, new hires in a company) who need a ready Linux desktop with GPU and the tools already installed.

## Product Purpose

SimCloud turns a GPU server into a private cloud of simulation desktops: a user opens a web page, logs in, picks an environment from a catalogue and, seconds later, has a private Linux desktop in the browser with the simulator or notebook already open. Nothing is installed on the user's computer and everyone works with the same versions. It can also run distributed training jobs.

## Positioning

A full graphical desktop per user (not just a notebook or a terminal), streamed with Selkies/WebRTC from a GPU container, with the user's own ROS 2 nodes able to join the session through a per-session Zenoh router. Self-service, shared, isolated and metered, matching the NIST cloud characteristics.

## Operating Context

- Flow: login (simcloud-api, Quarkus, JWT) → console (React, served by the FastAPI web application) → orchestrator (FastAPI, Docker) creates the session container → Traefik proxy + single-use link + signed cookie → desktop over WebRTC (coturn relay) → ROS 2 over Zenoh.
- Real server: RTX 3060, 16 GB RAM. A session is ready in 15–17 s.
- Eleven environments: Gazebo, Unitree Go2/G1, Stonefish mussel farm, four geoinformatics spaces, and a G1 reach training job.

## Capabilities and Constraints

- Sessions have no Internet access (egress firewall); data and weights are baked into the images.
- Users cannot become root; only `~/workspace` persists.
- Billing and plans are out of scope.

## Evidence on Hand

- Report: `/home/jorge/SimCloud_Report_LaTeX/` with real console screenshots in `figures/` (infra, catalogue, launch, studio, workspace, jupyter).
- Measured numbers in the report: 15–17 s session start, 76 tests / 85 % coverage, 24 end-to-end checks, training 3,143 → 10,332 steps/s with 1 → 8 actors, 90 % success after 3.5 M steps.
- No customers, prices or external benchmarks exist; do not invent them.

## Product Principles

- The server knows nothing about accounts or interface; the web side knows nothing about Docker or GPUs. They talk only through a REST contract.
- Assume every session may be hostile.
- Same environment for everyone, from day one.
