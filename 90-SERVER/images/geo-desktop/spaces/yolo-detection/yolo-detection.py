# ---
# jupyter:
#   jupytext:
#     text_representation:
#       extension: .py
#       format_name: percent
#   kernelspec:
#     display_name: Python 3 (ipykernel)
#     language: python
#     name: python3
# ---

# %% [markdown]
# # Objects in aerial images: YOLO with oriented boxes
#
# In aerial and satellite images, ships, planes or vehicles lie at any angle. Upright boxes fit
# them badly; **oriented bounding boxes (OBB)** turn with the object. Here:
#
# 1. a **YOLO11** model trained on **DOTA** (15 classes: plane, ship, storage tank, harbor,
#    vehicles, sports fields...) finds objects in aerial images;
# 2. the same model is trained a little further on **DOTA8**, a sample of 8 images: it shows the
#    workflow (dataset file, training, validation), not a useful model. For real work, upload a
#    dataset in the same format.
#
# - Weights and data: `/opt/geo/models`, `/opt/geo/data/dota8` (read-only). No Internet.
# - Results: this folder (`~/workspace/yolo-detection`), kept between sessions.
# - While training runs on the GPU the session counts as in use, even with the tab closed.

# %%
import shutil
from pathlib import Path

import matplotlib.pyplot as plt
import torch
import yaml
from ultralytics import YOLO

DATA = Path("/opt/geo/data/dota8")
OUT = Path.home() / "workspace" / "yolo-detection"
OUT.mkdir(parents=True, exist_ok=True)
device = 0 if torch.cuda.is_available() else "cpu"
print("PyTorch", torch.__version__, "| device:", torch.cuda.get_device_name(0) if device == 0 else "CPU (slow)")

val_images = sorted((DATA / "images" / "val").glob("*.jpg"))
print(len(val_images), "validation images")


def show(results, cols=2):
    """Plot Ultralytics results (images with their boxes) in a grid."""
    rows = (len(results) + cols - 1) // cols
    fig, axes = plt.subplots(rows, cols, figsize=(7 * cols, 7 * rows), squeeze=False)
    for ax, r in zip(axes.flat, results):
        ax.imshow(r.plot()[..., ::-1])  # plot() gives BGR
        ax.set_title(Path(r.path).name)
    for ax in axes.flat:
        ax.axis("off")
    plt.tight_layout()
    plt.show()


# %% [markdown]
# ## 1. Detection with a model trained on DOTA

# %%
obb = YOLO("yolo11n-obb.pt")  # found in /opt/geo/models
print(len(obb.names), "classes:", ", ".join(obb.names.values()))
results = obb.predict(val_images, imgsz=1024, conf=0.25, device=device, verbose=False)
show(results)

# %% [markdown]
# Each detection: class, confidence and the box as centre, width, height and **rotation**
# (radians), in pixels of the image.

# %%
r = results[0]
for cls, conf, (x, y, w, h, angle) in zip(r.obb.cls.tolist(), r.obb.conf.tolist(), r.obb.xywhr.tolist()):
    print(f"{obb.names[int(cls)]:18s} {conf:.2f}  centre ({x:6.0f}, {y:6.0f})  {w:5.0f} x {h:4.0f} px  "
          f"{torch.rad2deg(torch.tensor(angle)).item():6.1f} deg")

# %% [markdown]
# For comparison: the same size of model trained on everyday photos (COCO, upright boxes).
# It knows "airplane", "boat", "car"... but has rarely seen them from above.

# %%
coco = YOLO("yolo11n.pt")
show(coco.predict(val_images, imgsz=1024, conf=0.25, device=device, verbose=False))

# %% [markdown]
# ## 2. Training on your own data
#
# A YOLO dataset is a folder with `images/` and `labels/` (one `.txt` per image; for OBB one
# line per object: `class x1 y1 x2 y2 x3 y3 x4 y4`, corners normalised to 0..1) and a YAML file
# that says where the images are and what the classes are called. The dataset is copied here
# first: training writes a label cache next to the labels.

# %%
dataset = OUT / "data" / "dota8"
if not dataset.exists():
    shutil.copytree(DATA, dataset)
data_yaml = OUT / "data" / "dota8.yaml"
data_yaml.write_text(yaml.safe_dump({
    "path": str(dataset),
    "train": "images/train",
    "val": "images/val",
    "names": obb.names,
}, sort_keys=False))
print(data_yaml.read_text())

# %%
model = YOLO("yolo11n-obb.pt")  # start from the DOTA weights
model.train(
    data=str(data_yaml),
    epochs=20,
    imgsz=640,
    batch=4,
    device=device,
    workers=2,
    project=str(OUT / "runs"),
    name="dota8-obb",
    exist_ok=True,
    plots=True,
)

# %% [markdown]
# ## 3. Validation
#
# mAP50: mean average precision with boxes that overlap the true ones by at least 50 %;
# mAP50-95: averaged over stricter overlaps. With 4 validation images the numbers jump around:
# use a real validation set for real conclusions.

# %%
best = OUT / "runs" / "dota8-obb" / "weights" / "best.pt"
trained = YOLO(best)
metrics = trained.val(data=str(data_yaml), imgsz=640, device=device, verbose=False)
print(f"mAP50 {metrics.box.map50:.3f}   mAP50-95 {metrics.box.map:.3f}")
show(trained.predict(val_images, imgsz=640, conf=0.25, device=device, verbose=False))

# %% [markdown]
# Training curves and examples are in `runs/dota8-obb/` (`results.png`, `val_batch*_pred.jpg`),
# open them from the file browser on the left.
#
# ## Try next
#
# - Your own data: label images (e.g. with an annotation tool on your computer), export them in
#   YOLO OBB format, upload into this folder and point a new YAML file at them.
# - Larger images need `imgsz=1024` and a smaller `batch`; watch the GPU memory.
# - Export detections as a GIS layer: with the image's georeference (rasterio) the pixel corners
#   of each box become map coordinates; geopandas writes them as a GeoPackage for QGIS
#   (see the workbench space for rasterio and geopandas).
