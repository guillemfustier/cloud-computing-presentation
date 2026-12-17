#!/bin/bash
# Scaling test: the same training with 1, 2, 4 and 8 actors, a fixed number of steps each.
# Prints one line per run (median steps/s, time waiting for experience, time training).
#   scripts/scaling.sh                 # 1 2 4 8 actors, 600k steps, synchronous
#   MAX_LAG=1 scripts/scaling.sh 8     # only 8 actors, asynchronous
set -euo pipefail
cd "$(dirname "$0")/.."
STEPS=${STEPS:-600000}
export MAX_LAG=${MAX_LAG:-0}
RUN=$(date +%H%M%S)

for n in "${@:-1 2 4 8}"; do
  for actors in $n; do
    export JOB="scaling-$RUN-lag$MAX_LAG-$actors" TOTAL_STEPS=$STEPS
    docker compose up -d --scale actor="$actors" learner actor >/dev/null 2>&1
    # The learner exits when the job is done; the actors follow it
    docker compose wait learner >/dev/null
    echo -n "lag=$MAX_LAG "
    docker compose run --rm --no-deps --entrypoint python evaluate -m trainer.metrics
    docker compose rm -sf learner actor >/dev/null 2>&1
  done
done
