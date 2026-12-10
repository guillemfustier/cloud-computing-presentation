#!/bin/bash
# Opens the session's world when the KDE desktop starts (SIM_WORLD is set by the orchestrator).
[ -n "$SIM_WORLD" ] || exit 0
exec konsole --hold -e /usr/local/bin/sim "$SIM_WORLD"
