# geo-desktop

Session image for the geoinformatics environments (`environments/geo-*.yaml`, tag `geo`): the
Selkies desktop without ROS 2, with JupyterLab, PyTorch (CUDA 12.4), Ultralytics YOLO, TorchGeo,
rasterio, geopandas and QGIS. One image for all spaces; the environment's `GEO_SPACE` picks the
notebook that opens.

```bash
docker build -t geo-desktop:0.1 .     # ~15 GB, downloads data and weights (needs Internet)
```

The PyTorch wheels need an NVIDIA driver for CUDA 12 on the GPU machine (>= 525, 550+
recommended). Build it on every GPU node (or push it to a registry they pull from), like
sim-desktop.

## Spaces

| Environment | `GEO_SPACE` | Notebook | Data / weights (in the image) |
|---|---|---|---|
| geo-landuse-eurosat | landuse-eurosat | ResNet-18 fine-tuning, land use classes | EuroSAT RGB (27,000 Sentinel-2 tiles), ImageNet ResNet-18/50 |
| geo-yolo-detection | yolo-detection | YOLO11 oriented boxes: detection, training, validation | DOTA8, `yolo11n-obb.pt`, `yolo11n.pt` |
| geo-timeseries | timeseries | LSTM temperature forecast vs. simple baselines | Jena climate 2009-2016 |
| geo-workbench | workbench | GPU check, rasterio + NDVI on the GPU, geopandas, TorchGeo patches | synthetic raster made in the notebook |

Notebooks are kept as [jupytext](https://jupytext.readthedocs.io) files (`spaces/<space>/<space>.py`,
readable diffs) and converted to `.ipynb` while the image is built. A new space: a folder with
`<space>.py` here, an environment YAML with `GEO_SPACE: <space>`, the id in the tests
(`orchestrator/tests/test_geo.py`); data it needs goes into `prefetch.py`.

## How a session works

- **JupyterLab** (`geo-jupyter.sh`) runs under supervisord on `127.0.0.1:8888` only, without a
  token: it is reached from Firefox on the desktop, not from the network. The orchestrator
  watches it (`watch_process: jupyter-lab`); supervisord restarts it if it stops.
- The first time a space is opened its folder is copied from `/opt/geo/spaces` into the
  persistent workspace (`~/workspace/<space>`); later sessions keep the user's version. The
  workspace volume is shared by all environments of a user, so image content cannot simply be
  put there.
- At login Firefox opens the space's notebook (`geo-autostart.sh`). Desktop: JupyterLab, QGIS,
  workspace.
- **No Internet** (egress firewall): everything the notebooks use is downloaded at build time by
  `prefetch.py` into `/opt/geo/data`, `/opt/geo/models` and `/opt/geo/torch`; Ultralytics runs
  with `YOLO_OFFLINE=true`. Users bring their own data through the file upload of the Selkies
  side panel, or the operator allows a host with `SIM_EGRESS_ALLOW` (90-SERVER README).
- **Training counts as use**: the environments set `gpu_counts_as_activity: true`, so a session
  whose processes compute on the GPU is not stopped as idle while the user has the tab closed
  (only until `max_duration`). Needs `pid: host` for the orchestrator, like the VRAM per session
  (orchestrator README).
- Same hardening as sim-desktop: the user cannot become root.

| File | What |
|---|---|
| `Dockerfile` | the image |
| `constraints.txt`, `requirements.txt` | PyTorch (CUDA index) and the rest |
| `prefetch.py` | data, weights and fonts, downloaded while building |
| `geo-jupyter.sh`, `geo-jupyter.conf` | JupyterLab and its supervisord entry |
| `geo-autostart.sh`, `geo-autostart.desktop` | open the notebook at login |
| `jupyterlab-overrides.json` | no update or news checks (no Internet) |
| `desktop/`, `workspace-README.txt`, `workspace.bashrc` | desktop shortcut, workspace, terminals |
| `spaces/` | the notebooks |
