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
# # Land use from space: EuroSAT with a CNN
#
# **EuroSAT** has 27,000 Sentinel-2 image tiles (64 x 64 px, 10 m per pixel, RGB) from 34
# European countries, each labelled with one of 10 land use / land cover classes. Here a
# **ResNet-18** pre-trained on ImageNet is fine-tuned to recognise them (transfer learning).
#
# - Data: `/opt/geo/data/eurosat` (read-only, in the image). The session has no Internet.
# - Results: this folder (`~/workspace/landuse-eurosat`), kept between sessions.
# - While a cell trains on the GPU the session counts as in use, even with the browser tab
#   closed. It still ends at its maximum duration: save what you need.
#
# Helber et al., *EuroSAT: A Novel Dataset and Deep Learning Benchmark for Land Use and Land
# Cover Classification*, IEEE JSTARS 2019.

# %%
import time
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import torch
from sklearn.metrics import ConfusionMatrixDisplay, classification_report
from torch import nn
from torch.utils.data import DataLoader, Subset
from torchvision import models, transforms
from torchvision.datasets import EuroSAT

DATA = Path("/opt/geo/data")
OUT = Path.home() / "workspace" / "landuse-eurosat"
OUT.mkdir(parents=True, exist_ok=True)
device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
use_amp = device.type == "cuda"  # mixed precision: faster, less GPU memory
print("PyTorch", torch.__version__, "| device:", torch.cuda.get_device_name(0) if use_amp else "CPU (slow)")

# %% [markdown]
# ## 1. The data

# %%
plain = EuroSAT(root=str(DATA))
classes = plain.classes
targets = np.array(plain.targets)
print(f"{len(plain)} tiles, {len(classes)} classes")
for c, n in zip(classes, np.bincount(targets, minlength=len(classes))):
    print(f"  {c:22s} {n:5d}")

rng = np.random.default_rng(0)
fig, axes = plt.subplots(2, 5, figsize=(12, 5.5))
for c, ax in enumerate(axes.flat):
    img, _ = plain[int(rng.choice(np.flatnonzero(targets == c)))]
    ax.imshow(img)
    ax.set_title(classes[c], fontsize=9)
    ax.axis("off")
plt.tight_layout()
plt.show()

# %% [markdown]
# ## 2. Training and validation sets
#
# 80 % to train, 20 % to check the model on tiles it has never seen. Aerial images have no
# "up": flipping them is a cheap way to get more varied training data (augmentation).
# The images are normalised with the ImageNet statistics the network was pre-trained with.

# %%
IMG_SIZE = 64  # try 128: slower, usually a bit more accurate
BATCH = 128
MEAN, STD = (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)
train_tf = transforms.Compose([
    transforms.Resize(IMG_SIZE),
    transforms.RandomHorizontalFlip(),
    transforms.RandomVerticalFlip(),
    transforms.ToTensor(),
    transforms.Normalize(MEAN, STD),
])
eval_tf = transforms.Compose([transforms.Resize(IMG_SIZE), transforms.ToTensor(), transforms.Normalize(MEAN, STD)])

order = torch.randperm(len(plain), generator=torch.Generator().manual_seed(42)).tolist()
n_val = len(order) // 5
train_ds = Subset(EuroSAT(root=str(DATA), transform=train_tf), order[n_val:])
val_ds = Subset(EuroSAT(root=str(DATA), transform=eval_tf), order[:n_val])
train_dl = DataLoader(train_ds, batch_size=BATCH, shuffle=True, num_workers=3, pin_memory=True, persistent_workers=True)
val_dl = DataLoader(val_ds, batch_size=256, num_workers=3, pin_memory=True)
print(len(train_ds), "training tiles,", len(val_ds), "validation tiles")

# %% [markdown]
# ## 3. Model: ResNet-18 pre-trained on ImageNet
#
# Only the last layer is replaced (1000 ImageNet classes -> 10 EuroSAT classes); the rest
# starts from what the network learned on photos and is adjusted to satellite images.

# %%
model = models.resnet18(weights=models.ResNet18_Weights.DEFAULT)
model.fc = nn.Linear(model.fc.in_features, len(classes))
model = model.to(device)
print(f"{sum(p.numel() for p in model.parameters()) / 1e6:.1f} M parameters")

# %% [markdown]
# ## 4. Training

# %%
EPOCHS = 5
optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
scheduler = torch.optim.lr_scheduler.OneCycleLR(optimizer, max_lr=1e-3, total_steps=EPOCHS * len(train_dl))
scaler = torch.amp.GradScaler(device.type, enabled=use_amp)
loss_fn = nn.CrossEntropyLoss()


def predict(model, loader):
    """Predicted and true class of every tile in loader."""
    model.eval()
    preds, labels = [], []
    with torch.no_grad(), torch.autocast(device.type, enabled=use_amp):
        for x, y in loader:
            preds.append(model(x.to(device, non_blocking=True)).argmax(1).cpu())
            labels.append(y)
    return torch.cat(preds).numpy(), torch.cat(labels).numpy()


history = []
for epoch in range(EPOCHS):
    model.train()
    t0, total = time.time(), 0.0
    for x, y in train_dl:
        x, y = x.to(device, non_blocking=True), y.to(device, non_blocking=True)
        optimizer.zero_grad(set_to_none=True)
        with torch.autocast(device.type, enabled=use_amp):
            loss = loss_fn(model(x), y)
        scaler.scale(loss).backward()
        scaler.step(optimizer)
        scaler.update()
        scheduler.step()
        total += loss.item() * len(y)
    pred, true = predict(model, val_dl)
    history.append((total / len(train_ds), (pred == true).mean()))
    print(f"epoch {epoch + 1}/{EPOCHS}  loss {history[-1][0]:.3f}  "
          f"validation accuracy {history[-1][1]:.1%}  ({time.time() - t0:.0f} s)")

torch.save({"state_dict": model.state_dict(), "classes": classes, "img_size": IMG_SIZE}, OUT / "resnet18_eurosat.pt")
print("saved", OUT / "resnet18_eurosat.pt")

# %% [markdown]
# ## 5. How good is it?
#
# The confusion matrix shows which classes get mixed up: typically the ones that also look
# alike to us (annual crop / permanent crop / pasture, highway / river).

# %%
pred, true = predict(model, val_dl)
print(classification_report(true, pred, target_names=classes, digits=3))
fig, ax = plt.subplots(figsize=(8, 8))
ConfusionMatrixDisplay.from_predictions(true, pred, display_labels=classes, xticks_rotation=60,
                                        colorbar=False, ax=ax, normalize="true", values_format=".2f")
plt.tight_layout()
plt.show()

# %%
wrong = np.flatnonzero(pred != true)[:10]
fig, axes = plt.subplots(2, 5, figsize=(12, 5.5))
for ax, i in zip(axes.flat, wrong):
    img, _ = plain[order[i]]  # val_ds[i] is tile order[i] of the dataset
    ax.imshow(img)
    ax.set_title(f"is {classes[true[i]]}\nsaid {classes[pred[i]]}", fontsize=8)
    ax.axis("off")
for ax in axes.flat:
    ax.axis("off")
plt.suptitle("Mistakes")
plt.tight_layout()
plt.show()

# %% [markdown]
# ## Try next
#
# - `IMG_SIZE = 128`, or ResNet-50 (`models.resnet50(weights=models.ResNet50_Weights.DEFAULT)`,
#   its weights are in the image too). Watch the time per epoch and the GPU memory
#   (`torch.cuda.max_memory_allocated()`).
# - Freeze everything except `model.fc` (`requires_grad = False`): how much worse, how much faster?
# - Add rotations by 90 degrees to the augmentation.
# - Classify your own Sentinel-2 tiles: upload them into this folder, cut them into 64 x 64 px
#   pieces, and use the saved model (`torch.load(OUT / "resnet18_eurosat.pt")`).
