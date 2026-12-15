#!/bin/bash
# JupyterLab of the session, started by supervisord (geo-jupyter.conf). Only on 127.0.0.1: it is
# reached from Firefox on the desktop, never from the network, so it needs no token.
# The first time a space is used, its notebooks are copied into the persistent workspace
# (~/workspace/<space>). They are not copied again: the user's changes are kept. To get the
# original back: delete or rename the folder and open a new session (or copy from /opt/geo/spaces).
export HOME=/home/ubuntu
WS="$HOME/workspace"
SRC="/opt/geo/spaces/${GEO_SPACE:-}"
if [ -n "${GEO_SPACE:-}" ] && [ -d "$SRC" ] && [ ! -e "$WS/$GEO_SPACE" ]; then
  cp -r "$SRC" "$WS/$GEO_SPACE"
fi
source /opt/geo/venv/bin/activate
cd "$WS" || exit 1
exec jupyter lab \
  --ip=127.0.0.1 --port=8888 --no-browser \
  --ServerApp.token= --ServerApp.password= \
  --ServerApp.root_dir="$WS"
