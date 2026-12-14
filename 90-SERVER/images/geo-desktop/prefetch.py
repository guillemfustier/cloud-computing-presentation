"""Downloads, while the image is built, everything the notebooks need: sessions have no Internet
(egress firewall). Runs as root with the image's Python (/opt/geo/venv). Fails the build if
something is missing, rather than leaving a notebook that breaks in the session."""
import os
import shutil
import urllib.request
import zipfile
from pathlib import Path

GEO = Path("/opt/geo")
DATA = GEO / "data"
MODELS = GEO / "models"

DOTA8_URL = "https://github.com/ultralytics/assets/releases/download/v0.0.0/dota8.zip"
JENA_URL = "https://storage.googleapis.com/tensorflow/tf-keras-datasets/jena_climate_2009_2016.csv.zip"


def fetch_zip(url: str, dest: Path) -> None:
    """Download a zip and unpack it into dest."""
    print("download", url, flush=True)
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / "download.zip"
    with urllib.request.urlopen(url, timeout=600) as r, open(archive, "wb") as f:
        shutil.copyfileobj(r, f)
    with zipfile.ZipFile(archive) as z:
        z.extractall(dest)
    archive.unlink()
    shutil.rmtree(dest / "__MACOSX", ignore_errors=True)


def eurosat() -> None:
    """EuroSAT RGB, 27,000 Sentinel-2 tiles of 64x64 px in 10 classes -> data/eurosat/2750"""
    from torchvision.datasets import EuroSAT

    ds = EuroSAT(root=str(DATA), download=True)
    assert len(ds) == 27000 and len(ds.classes) == 10, (len(ds), ds.classes)
    for z in (DATA / "eurosat").glob("*.zip"):
        z.unlink()


def dota8() -> None:
    """DOTA8: 8 aerial images with oriented boxes (Ultralytics' sample of DOTA v1) -> data/dota8"""
    fetch_zip(DOTA8_URL, DATA)
    for split in ("train", "val"):
        images = list((DATA / "dota8" / "images" / split).glob("*.jpg"))
        labels = list((DATA / "dota8" / "labels" / split).glob("*.txt"))
        assert images and len(images) == len(labels), (split, len(images), len(labels))


def jena_climate() -> None:
    """Weather station Jena 2009-2016, every 10 minutes (Max Planck Institute for Biogeochemistry)"""
    fetch_zip(JENA_URL, DATA / "jena_climate")
    csv = DATA / "jena_climate" / "jena_climate_2009_2016.csv"
    assert csv.stat().st_size > 40_000_000, csv


def yolo() -> None:
    """Ultralytics settings for the user, YOLO11 weights in models/, plot fonts."""
    from ultralytics import settings

    settings.update(
        datasets_dir=str(DATA),
        weights_dir=str(MODELS),  # YOLO("yolo11n.pt") finds the weights here from any folder
        runs_dir="/home/ubuntu/workspace/runs",
        sync=False,
    )
    MODELS.mkdir(parents=True, exist_ok=True)
    os.chdir(MODELS)  # Ultralytics downloads weights into the current folder
    from ultralytics import YOLO
    from ultralytics.utils.checks import check_font

    for weights in ("yolo11n.pt", "yolo11n-obb.pt"):  # COCO detection (also used by the AMP check), DOTA oriented boxes
        YOLO(weights)
        assert (MODELS / weights).is_file(), weights
    for font in ("Arial.ttf", "Arial.Unicode.ttf"):
        check_font(font)


def imagenet_weights() -> None:
    """ImageNet weights for transfer learning (TORCH_HOME=/opt/geo/torch)."""
    from torchvision import models

    models.resnet18(weights=models.ResNet18_Weights.DEFAULT)
    models.resnet50(weights=models.ResNet50_Weights.DEFAULT)


if __name__ == "__main__":
    DATA.mkdir(parents=True, exist_ok=True)
    eurosat()
    dota8()
    jena_climate()
    yolo()
    imagenet_weights()
    print("prefetch done", flush=True)
