#!/bin/bash
# Opens the session's notebook in Firefox when the KDE desktop starts (GEO_SPACE is set by the
# environment). Waits for JupyterLab (geo-jupyter), which starts at the same time.
[ -n "${GEO_SPACE:-}" ] || exit 0
LAB=http://127.0.0.1:8888/lab
for _ in $(seq 120); do
  curl -fs -o /dev/null http://127.0.0.1:8888/api/status && break
  sleep 1
done
if [ -f "$HOME/workspace/$GEO_SPACE/$GEO_SPACE.ipynb" ]; then
  LAB="$LAB/tree/$GEO_SPACE/$GEO_SPACE.ipynb"
fi
exec xdg-open "$LAB"
