# Session image for the geoinformatics environments (environments/geo-*.yaml, tag "geo"):
# the Selkies desktop (same pinned base as 99-CODE-DEMO) without ROS 2, plus
#  - JupyterLab with PyTorch (CUDA 12.4), Ultralytics YOLO, TorchGeo, rasterio, geopandas,
#    started by supervisord on 127.0.0.1:8888 and opened in Firefox when the desktop starts.
#    GEO_SPACE (set by the environment) picks the notebook: spaces/<space>/<space>.py, converted
#    to .ipynb here and copied into ~/workspace/<space>/ the first time.
#  - QGIS and the GDAL command line tools.
#  - everything the notebooks use, downloaded now (prefetch.py): sessions have no Internet.
#  - the same hardening as sim-desktop (no way to become root, see there).
# The PyTorch wheels need an NVIDIA driver for CUDA 12 on the host (>= 525, 550+ recommended).
#
#   docker build -t geo-desktop:0.1 .
FROM ghcr.io/selkies-project/nvidia-egl-desktop:24.04@sha256:7e9f85c6839a6156dcfd9b529a82b33c881949003346c92b938dba6aadcfb3cc

USER root
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      qgis python3-qgis gdal-bin python3-venv curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# Python for the notebooks, separate from the system one (QGIS and the desktop keep theirs).
# PyTorch first, from its CUDA index; constraints.txt keeps the other packages from replacing it.
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu124
COPY requirements.txt constraints.txt /opt/geo/
RUN python3 -m venv /opt/geo/venv \
 && /opt/geo/venv/bin/pip install --no-cache-dir --upgrade pip \
 && /opt/geo/venv/bin/pip install --no-cache-dir --index-url ${TORCH_INDEX} -r /opt/geo/constraints.txt \
 && /opt/geo/venv/bin/pip install --no-cache-dir -r /opt/geo/requirements.txt -c /opt/geo/constraints.txt

# Datasets, weights and fonts (see prefetch.py). Ultralytics keeps its settings and fonts in
# YOLO_CONFIG_DIR: the user's, so it can write there at run time.
ENV TORCH_HOME=/opt/geo/torch \
    YOLO_CONFIG_DIR=/home/ubuntu/.config/Ultralytics
COPY prefetch.py /opt/geo/prefetch.py
RUN mkdir -p "$YOLO_CONFIG_DIR" \
 && /opt/geo/venv/bin/python /opt/geo/prefetch.py \
 && chown -R 1000:1000 /home/ubuntu/.config \
 && chmod -R a+rX /opt/geo
# From here on Ultralytics does not try the network (no update checks, no downloads)
ENV YOLO_OFFLINE=true

# Notebooks: jupytext sources in the repository, notebooks in the image
COPY spaces/ /opt/geo/spaces/
# The build runs as root with HOME=/home/ubuntu: prefetch (matplotlib cache) and jupytext
# (~/.local/share/jupyter) leave root-owned files there, and JupyterLab, run as the user,
# then cannot create its runtime dir and exits. Give the whole home back to the user.
RUN for f in /opt/geo/spaces/*/*.py; do /opt/geo/venv/bin/jupytext --to ipynb "$f" && rm "$f"; done \
 && chmod -R a+rX /opt/geo/spaces \
 && find /home/ubuntu -xdev -user root -exec chown -h 1000:1000 {} +
COPY jupyterlab-overrides.json /opt/geo/venv/share/jupyter/lab/settings/overrides.json

# JupyterLab under supervisord (like zenohd in sim-desktop), Firefox on the notebook at login
COPY geo-jupyter.sh /usr/local/bin/geo-jupyter
COPY geo-jupyter.conf /etc/supervisor/conf.d/geo-jupyter.conf
COPY geo-autostart.sh /usr/local/bin/geo-autostart
COPY geo-autostart.desktop /etc/xdg/autostart/geo-autostart.desktop
RUN chmod 755 /usr/local/bin/geo-jupyter /usr/local/bin/geo-autostart

# Desktop shortcuts, workspace, Python of the notebooks in every terminal
COPY --chown=1000:1000 desktop/ /home/ubuntu/Desktop/
COPY --chown=1000:1000 workspace-README.txt /home/ubuntu/workspace/README.txt
COPY workspace.bashrc /tmp/workspace.bashrc
RUN cp /usr/share/applications/org.qgis.qgis.desktop /home/ubuntu/Desktop/qgis.desktop \
 && chown 1000:1000 /home/ubuntu/Desktop/qgis.desktop \
 && chmod 755 /home/ubuntu/Desktop/*.desktop \
 && cat /tmp/workspace.bashrc >> /home/ubuntu/.bashrc && rm /tmp/workspace.bashrc \
 && ln -s /home/ubuntu/workspace /home/ubuntu/Desktop/workspace \
 && chown -h 1000:1000 /home/ubuntu/Desktop/workspace

# Hardening, as in sim-desktop
RUN sed -i -E 's#^(touch|chmod 777) /dev/input/#LD_PRELOAD= \1 /dev/input/#' /etc/entrypoint.sh \
 && grep -q "^LD_PRELOAD= touch /dev/input/" /etc/entrypoint.sh \
 && rm -f /usr/bin/sudo-root /etc/sudoers.d/* \
 && gpasswd -d ubuntu sudo \
 && find / -xdev -type f \( -perm -4000 -o -perm -2000 \) -exec chmod ug-s {} + \
 && ! find / -xdev -type f \( -perm -4000 -o -perm -2000 \) | grep -q .
USER 1000
