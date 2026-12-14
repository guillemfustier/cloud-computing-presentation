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
# # Geo workbench: GPU, rasters and vectors
#
# A free space for your own work, with a tour of the tools:
#
# 1. the GPU of this session and what it is worth compared with the CPU;
# 2. a multispectral raster (GeoTIFF) with **rasterio**, NDVI computed on the GPU;
# 3. vegetation areas as polygons with **geopandas**, saved for **QGIS** (icon on the desktop);
# 4. image patches for deep learning with **TorchGeo**.
#
# The raster is synthetic (made up in section 2: fields, a river, a town), because the session
# has no Internet. To work with real data, upload it into this folder.
#
# - Results: `~/workspace/workbench/output`, kept between sessions.
# - Also installed: PyTorch, torchvision, Ultralytics (YOLO), scikit-learn, pandas, GDAL tools
#   in the terminal (`gdalinfo`, `ogr2ogr`...). Pre-trained weights: `/opt/geo/models`,
#   `/opt/geo/torch`.

# %%
import importlib.metadata as md
import subprocess
import time
from pathlib import Path

import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
import rasterio
import torch
from rasterio.features import rasterize, shapes
from rasterio.plot import show
from rasterio.transform import from_origin
from scipy.spatial import cKDTree
from shapely.geometry import shape

OUT = Path.home() / "workspace" / "workbench" / "output"
OUT.mkdir(parents=True, exist_ok=True)
device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
for pkg in ("torch", "torchvision", "ultralytics", "torchgeo", "rasterio", "geopandas", "jupyterlab"):
    print(f"{pkg:12s} {md.version(pkg)}")
print(f"{'GDAL':12s} {rasterio.__gdal_version__}")

# %% [markdown]
# ## 1. The GPU

# %%
try:
    print(subprocess.run(["nvidia-smi"], capture_output=True, text=True, timeout=30).stdout)
except FileNotFoundError:
    print("nvidia-smi not found")
if device.type == "cuda":
    props = torch.cuda.get_device_properties(0)
    print(f"{props.name}: {props.total_memory / 2**30:.1f} GB, compute capability {props.major}.{props.minor}")
    print("Note: the session may only use part of this memory (its environment's share).")
else:
    print("No GPU visible: everything below runs on the CPU.")

# %%
def tflops(dev, n, dtype=torch.float32, reps=5):
    """Matrix multiplications per second, in trillions of floating point operations."""
    a = torch.randn(n, n, device=dev, dtype=dtype)
    b = torch.randn(n, n, device=dev, dtype=dtype)
    a @ b  # warm-up
    if dev.type == "cuda":
        torch.cuda.synchronize()
    t0 = time.perf_counter()
    for _ in range(reps):
        a @ b
    if dev.type == "cuda":
        torch.cuda.synchronize()
    return 2 * n**3 * reps / (time.perf_counter() - t0) / 1e12


print(f"CPU  float32: {tflops(torch.device('cpu'), 2048):7.2f} TFLOPS")
if device.type == "cuda":
    print(f"GPU  float32: {tflops(device, 4096):7.2f} TFLOPS")
    print(f"GPU  float16: {tflops(device, 4096, torch.float16):7.2f} TFLOPS  (what mixed precision uses)")

# %% [markdown]
# ## 2. A multispectral raster
#
# Four bands like Sentinel-2 at 10 m: blue, green, red and near infrared (NIR), as reflectance
# x 10,000 in 16-bit integers. Georeferenced in ETRS89 / UTM zone 32N (EPSG:25832), near Münster.
# Plants reflect a lot of NIR and absorb red: that is what NDVI measures.

# %%
H = W = 600  # 6 x 6 km
transform = from_origin(400_000, 5_760_000, 10, 10)  # top-left corner, pixel size in metres
CRS = "EPSG:25832"
rng = np.random.default_rng(7)

# Fields: each pixel belongs to the nearest of 80 random points; each field gets a crop vigour
yy, xx = np.mgrid[0:H, 0:W]
_, field = cKDTree(rng.uniform(0, H, size=(80, 2))).query(np.c_[yy.ravel(), xx.ravel()])
vigour = rng.uniform(0.0, 1.0, size=80)[field.reshape(H, W)]
blue, green, red, nir = 0.08 - 0.03 * vigour, 0.10 - 0.02 * vigour, 0.14 - 0.10 * vigour, 0.20 + 0.30 * vigour
river = np.abs(yy - (300 + 60 * np.sin(xx / 90))) < 6
town = (np.abs(yy - 140) < 60) & (np.abs(xx - 450) < 80)
for band, water, built in ((blue, 0.06, 0.16), (green, 0.05, 0.17), (red, 0.03, 0.19), (nir, 0.02, 0.22)):
    band[river], band[town] = water, built
bands = np.stack([blue, green, red, nir]) + rng.normal(0, 0.005, size=(4, H, W))
bands = (np.clip(bands, 0, 1) * 10_000).astype("uint16")

scene = OUT / "scene.tif"
profile = dict(driver="GTiff", height=H, width=W, count=4, dtype="uint16", crs=CRS, transform=transform,
               compress="deflate", tiled=True)
with rasterio.open(scene, "w", **profile) as dst:
    dst.write(bands)
    for i, name in enumerate(("blue", "green", "red", "nir"), start=1):
        dst.set_band_description(i, name)
print("written", scene)

# %%
with rasterio.open(scene) as src:
    print(src.crs, "| pixel", src.res, "m | bounds", src.bounds)
    print("bands:", src.descriptions)
    rgb = src.read([3, 2, 1]).astype("float32") / 2500  # brightened for display
    red, nir = src.read(3), src.read(4)
    transform, crs = src.transform, src.crs

fig, ax = plt.subplots(figsize=(7, 7))
show(np.clip(rgb, 0, 1), transform=transform, ax=ax, title="True colour (synthetic)")
plt.show()

# %% [markdown]
# ## 3. NDVI on the GPU
#
# NDVI = (NIR - red) / (NIR + red): from -1 to 1, above about 0.5 dense vegetation. On a
# 600 x 600 raster the GPU is no faster than numpy (copying takes longer than computing); on
# whole Sentinel-2 scenes (10,980 x 10,980 px) or stacks of many dates it is.

# %%
r = torch.from_numpy(red.astype("float32")).to(device)
n = torch.from_numpy(nir.astype("float32")).to(device)
ndvi = ((n - r) / (n + r).clamp(min=1)).cpu().numpy()

ndvi_path = OUT / "ndvi.tif"
with rasterio.open(ndvi_path, "w", **{**profile, "count": 1, "dtype": "float32"}) as dst:
    dst.write(ndvi, 1)
    dst.set_band_description(1, "ndvi")
print(f"NDVI from {ndvi.min():.2f} to {ndvi.max():.2f}, written to {ndvi_path}")

# %% [markdown]
# ## 4. Vegetation as polygons
#
# Pixels with NDVI > 0.5 become polygons (vectorising), with their area and mean NDVI. The
# GeoPackage opens in QGIS together with the two GeoTIFFs.

# %%
mask = ndvi > 0.5
polys = [shape(geom) for geom, _ in shapes(mask.astype("uint8"), mask=mask, transform=transform)]
veg = gpd.GeoDataFrame(geometry=polys, crs=crs)
veg["area_ha"] = veg.area / 10_000
veg = veg[veg["area_ha"] >= 1].reset_index(drop=True)  # drop specks below 1 ha
ids = rasterize(((g, i + 1) for i, g in enumerate(veg.geometry)), out_shape=ndvi.shape, transform=transform)
sums = np.bincount(ids.ravel(), weights=ndvi.ravel(), minlength=len(veg) + 1)
counts = np.bincount(ids.ravel(), minlength=len(veg) + 1)
veg["ndvi_mean"] = sums[1:] / np.maximum(counts[1:], 1)

gpkg = OUT / "vegetation.gpkg"
veg.to_file(gpkg, layer="vegetation", driver="GPKG")
print(f"{len(veg)} areas, {veg['area_ha'].sum():.0f} ha in total, written to {gpkg}")
centre = veg.dissolve().centroid.to_crs(4326).iloc[0]
print(f"centre of the vegetation: {centre.y:.4f} N, {centre.x:.4f} E")
veg.sort_values("area_ha", ascending=False).head()

# %%
fig, ax = plt.subplots(figsize=(8, 7))
image = ax.imshow(ndvi, cmap="RdYlGn", vmin=-0.2, vmax=0.9,
                  extent=(transform.c, transform.c + W * transform.a, transform.f + H * transform.e, transform.f))
veg.boundary.plot(ax=ax, color="black", linewidth=0.5)
fig.colorbar(image, ax=ax, label="NDVI")
ax.set_title("NDVI and vegetation areas (> 0.5, >= 1 ha)")
ax.set_xlabel("easting (m)")
ax.set_ylabel("northing (m)")
plt.show()

# %% [markdown]
# ## 5. Patches for deep learning with TorchGeo
#
# TorchGeo reads georeferenced rasters as a dataset and cuts random patches from them, which is
# what a segmentation or classification network trains on. (Its built-in datasets and
# pre-trained weights download from the Internet, which this session does not have: point it
# at files you upload.)

# %%
from torch.utils.data import DataLoader  # noqa: E402
from torchgeo.datasets import RasterDataset, stack_samples  # noqa: E402
from torchgeo.samplers import RandomGeoSampler  # noqa: E402


class Scene(RasterDataset):
    filename_glob = "scene.tif"
    is_image = True


dataset = Scene(paths=str(OUT))
loader = DataLoader(dataset, sampler=RandomGeoSampler(dataset, size=64, length=8), batch_size=8,
                    collate_fn=stack_samples)
batch = next(iter(loader))
print("batch of patches:", tuple(batch["image"].shape), "(patches, bands, height, width)")

fig, axes = plt.subplots(1, 8, figsize=(16, 2.4))
for ax, patch in zip(axes, batch["image"]):
    ax.imshow(np.clip(patch[[2, 1, 0]].permute(1, 2, 0).numpy() / 2500, 0, 1))
    ax.axis("off")
plt.show()

# %% [markdown]
# ## Your turn
#
# - Upload a real GeoTIFF (e.g. a Sentinel-2 or orthophoto tile) into `~/workspace/workbench`
#   and repeat sections 2-4 with it. `gdalinfo <file>` in a terminal shows what is inside.
# - Open `output/` in QGIS: drag the files onto the map, style NDVI with a colour ramp.
# - Train a model on patches from section 5 (see the EuroSAT space for a training loop).
