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
# # Time series: forecasting the weather with an LSTM
#
# Eight years of measurements from the weather station of the Max Planck Institute for
# Biogeochemistry in **Jena** (2009-2016, every 10 minutes: temperature, pressure, humidity,
# wind...). An **LSTM** (a recurrent neural network) looks at the last 24 hours and predicts
# the temperature of the next 24 hours, hour by hour. It has to beat two simple rules to be
# worth anything: "it stays as it is now" and "it will be like yesterday".
#
# The same recipe works for other geo time series: NDVI of a field through the season, river
# levels, air quality, traffic counts.
#
# - Data: `/opt/geo/data/jena_climate` (read-only, in the image). No Internet.
# - Results: this folder (`~/workspace/timeseries`), kept between sessions.

# %%
import time
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import torch
from torch import nn
from torch.utils.data import DataLoader, Dataset

CSV = Path("/opt/geo/data/jena_climate/jena_climate_2009_2016.csv")
OUT = Path.home() / "workspace" / "timeseries"
OUT.mkdir(parents=True, exist_ok=True)
device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
print("PyTorch", torch.__version__, "| device:", torch.cuda.get_device_name(0) if device.type == "cuda" else "CPU")

# %% [markdown]
# ## 1. The data, one value per hour

# %%
raw = pd.read_csv(CSV)
raw.index = pd.to_datetime(raw.pop("Date Time"), format="%d.%m.%Y %H:%M:%S")
df = raw.iloc[5::6].copy()  # every 6th row: hourly instead of every 10 minutes
for col in ("wv (m/s)", "max. wv (m/s)"):
    df.loc[df[col] < 0, col] = 0.0  # a few broken readings of -9999
print(f"{len(df)} hours, {df.index[0]:%Y-%m-%d} to {df.index[-1]:%Y-%m-%d}")
df.describe().T[["mean", "std", "min", "max"]].round(1)

# %%
fig, axes = plt.subplots(3, 1, figsize=(12, 7), sharex=True)
for ax, col in zip(axes, ("T (degC)", "p (mbar)", "rh (%)")):
    df[col].plot(ax=ax, lw=0.3)
    ax.set_ylabel(col)
plt.tight_layout()
plt.show()

# %% [markdown]
# ## 2. Features
#
# A network does better with inputs on similar scales and without "jumps" that are not real:
# wind direction 359 deg and 1 deg are neighbours, so wind becomes an (x, y) vector; time of day
# and of year become sine / cosine pairs. Everything is then standardised with the mean and
# standard deviation of the **training** years only.

# %%
wd = np.deg2rad(df.pop("wd (deg)"))
wv = df["wv (m/s)"]
features = pd.DataFrame({
    "T": df["T (degC)"],
    "p": df["p (mbar)"],
    "rh": df["rh (%)"],
    "VPdef": df["VPdef (mbar)"],
    "wx": wv * np.cos(wd),
    "wy": wv * np.sin(wd),
}, index=df.index)
seconds = df.index.map(pd.Timestamp.timestamp)
day, year = 24 * 60 * 60, 365.2425 * 24 * 60 * 60
features["day_sin"], features["day_cos"] = np.sin(seconds * 2 * np.pi / day), np.cos(seconds * 2 * np.pi / day)
features["year_sin"], features["year_cos"] = np.sin(seconds * 2 * np.pi / year), np.cos(seconds * 2 * np.pi / year)

# In time order: 70 % train, 20 % validation, 10 % test. Never shuffle across these borders.
n = len(features)
train_end, val_end = int(n * 0.7), int(n * 0.9)
mean, std = features[:train_end].mean(), features[:train_end].std()
norm = ((features - mean) / std).astype("float32")
T_MEAN, T_STD = mean["T"], std["T"]
print("train until", features.index[train_end - 1].date(), "| validation until", features.index[val_end - 1].date())

# %% [markdown]
# ## 3. Windows: 24 hours in, the next 24 hours of temperature out

# %%
IN_STEPS, OUT_STEPS = 24, 24
T_COL = list(norm.columns).index("T")


class Windows(Dataset):
    def __init__(self, values: np.ndarray):
        self.x = torch.from_numpy(values)

    def __len__(self):
        return len(self.x) - IN_STEPS - OUT_STEPS + 1

    def __getitem__(self, i):
        return self.x[i:i + IN_STEPS], self.x[i + IN_STEPS:i + IN_STEPS + OUT_STEPS, T_COL]


values = norm.to_numpy()
train_ds, val_ds, test_ds = Windows(values[:train_end]), Windows(values[train_end:val_end]), Windows(values[val_end:])
train_dl = DataLoader(train_ds, batch_size=256, shuffle=True)
val_dl = DataLoader(val_ds, batch_size=1024)
test_dl = DataLoader(test_ds, batch_size=1024)
print(len(train_ds), "training windows,", len(val_ds), "validation,", len(test_ds), "test")

# %% [markdown]
# ## 4. Baselines
#
# Mean absolute error (MAE) in degrees Celsius over the 24 predicted hours.

# %%
def mae_celsius(pred, true):
    return float((pred - true).abs().mean() * T_STD)


def baseline_mae(loader, rule):
    errors, count = 0.0, 0
    for x, y in loader:
        errors += mae_celsius(rule(x), y) * len(y)
        count += len(y)
    return errors / count


persistence = lambda x: x[:, -1:, T_COL].expand(-1, OUT_STEPS)  # noqa: E731  "stays as it is now"
yesterday = lambda x: x[:, -OUT_STEPS:, T_COL]  # noqa: E731  "like the same hour yesterday"
baselines = {
    "stays as now": baseline_mae(test_dl, persistence),
    "like yesterday": baseline_mae(test_dl, yesterday),
}
for name, mae in baselines.items():
    print(f"{name:15s} test MAE {mae:.2f} degC")

# %% [markdown]
# ## 5. The LSTM

# %%
class Forecaster(nn.Module):
    def __init__(self, n_features, hidden=128, layers=2):
        super().__init__()
        self.lstm = nn.LSTM(n_features, hidden, num_layers=layers, batch_first=True, dropout=0.1)
        self.head = nn.Linear(hidden, OUT_STEPS)

    def forward(self, x):
        out, _ = self.lstm(x)
        return self.head(out[:, -1])  # from the state after the last input hour


model = Forecaster(values.shape[1]).to(device)
optimizer = torch.optim.Adam(model.parameters(), lr=1e-3)
loss_fn = nn.MSELoss()


def evaluate(loader):
    model.eval()
    errors, count = 0.0, 0
    with torch.no_grad():
        for x, y in loader:
            pred = model(x.to(device)).cpu()
            errors += mae_celsius(pred, y) * len(y)
            count += len(y)
    return errors / count


EPOCHS = 10
best_val = float("inf")
for epoch in range(EPOCHS):
    model.train()
    t0 = time.time()
    for x, y in train_dl:
        x, y = x.to(device), y.to(device)
        optimizer.zero_grad(set_to_none=True)
        loss = loss_fn(model(x), y)
        loss.backward()
        optimizer.step()
    val_mae = evaluate(val_dl)
    if val_mae < best_val:  # keep the best epoch, not the last
        best_val = val_mae
        torch.save(model.state_dict(), OUT / "lstm_jena.pt")
    print(f"epoch {epoch + 1}/{EPOCHS}  validation MAE {val_mae:.2f} degC  ({time.time() - t0:.0f} s)")

model.load_state_dict(torch.load(OUT / "lstm_jena.pt", weights_only=True))
print(f"\nLSTM           test MAE {evaluate(test_dl):.2f} degC")
for name, mae in baselines.items():
    print(f"{name:15s} test MAE {mae:.2f} degC")

# %% [markdown]
# ## 6. Some forecasts from the test years

# %%
model.eval()
fig, axes = plt.subplots(3, 1, figsize=(12, 9))
hours = np.arange(-IN_STEPS, OUT_STEPS)
for ax, i in zip(axes, (100, 2000, 5000)):
    x, y = test_ds[i]
    with torch.no_grad():
        pred = model(x[None].to(device)).cpu()[0]
    to_c = lambda t: t.numpy() * T_STD + T_MEAN  # noqa: E731
    start = features.index[val_end + i + IN_STEPS]
    ax.plot(hours[:IN_STEPS], to_c(x[:, T_COL]), "k-", label="last 24 h")
    ax.plot(hours[IN_STEPS:], to_c(y), "g-", label="what happened")
    ax.plot(hours[IN_STEPS:], to_c(pred), "r--", label="LSTM")
    ax.plot(hours[IN_STEPS:], to_c(yesterday(x[None])[0]), ":", color="grey", label="like yesterday")
    ax.axvline(0, color="grey", lw=0.5)
    ax.set_title(f"from {start:%Y-%m-%d %H:%M}")
    ax.set_ylabel("degC")
axes[0].legend(loc="upper left")
axes[-1].set_xlabel("hours from now")
plt.tight_layout()
plt.show()

# %% [markdown]
# ## Try next
#
# - Longer history (`IN_STEPS = 72`) or a longer forecast. How quickly does the error grow
#   with the hours ahead? (Compute the MAE per output hour.)
# - Leave out features (e.g. the time of year) and see what they were worth.
# - Replace the LSTM with a 1D convolution or a small Transformer (`nn.TransformerEncoder`).
# - Your own series: upload a CSV with a time column into this folder and adapt sections 1-2.
