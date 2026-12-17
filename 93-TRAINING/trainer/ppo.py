"""PPO, split in two: the actors only run the network forward with NumPy (no PyTorch needed to
collect experience), the learner trains it with PyTorch and publishes the weights as .npz."""
import io

import numpy as np

HIDDEN = (128, 128)


# ---------------------------------------------------------------- actor side (NumPy only)

class NumpyPolicy:
    """Policy and value networks read from the .npz the learner publishes."""

    def __init__(self, blob: bytes):
        z = np.load(io.BytesIO(blob))
        self.version = int(z["version"])
        self.pi = [(z[f"pi.{i}.w"], z[f"pi.{i}.b"]) for i in range(len(HIDDEN) + 1)]
        self.v = [(z[f"v.{i}.w"], z[f"v.{i}.b"]) for i in range(len(HIDDEN) + 1)]
        self.log_std = z["log_std"]
        self.obs_mean, self.obs_std = z["obs_mean"], np.sqrt(z["obs_var"] + 1e-8)

    @staticmethod
    def _mlp(layers, x):
        for w, b in layers[:-1]:
            x = np.tanh(x @ w.T + b)
        w, b = layers[-1]
        return x @ w.T + b

    def normalize(self, obs: np.ndarray) -> np.ndarray:
        return np.clip((obs - self.obs_mean) / self.obs_std, -10, 10).astype(np.float32)

    def act(self, obs_n: np.ndarray, rng: np.random.Generator) -> tuple[np.ndarray, float, float]:
        mean = self._mlp(self.pi, obs_n)
        std = np.exp(self.log_std)
        a = mean + std * rng.standard_normal(mean.shape)
        logp = -0.5 * (((a - mean) / std) ** 2).sum() - self.log_std.sum() - 0.5 * len(a) * np.log(2 * np.pi)
        return a.astype(np.float32), float(logp), float(self.value(obs_n))

    def mean_action(self, obs_n: np.ndarray) -> np.ndarray:
        return self._mlp(self.pi, obs_n)

    def value(self, obs_n: np.ndarray) -> float:
        return float(self._mlp(self.v, obs_n)[0])


# ---------------------------------------------------------------- learner side (PyTorch)

class RunningMeanStd:
    def __init__(self, dim: int):
        self.mean, self.var, self.count = np.zeros(dim), np.ones(dim), 1e-4

    def update(self, x: np.ndarray) -> None:
        bm, bv, n = x.mean(0), x.var(0), len(x)
        delta, tot = bm - self.mean, self.count + n
        self.mean = self.mean + delta * n / tot
        self.var = (self.var * self.count + bv * n + delta**2 * self.count * n / tot) / tot
        self.count = tot

    def state(self) -> dict:
        return {"mean": self.mean, "var": self.var, "count": self.count}

    def load(self, s: dict) -> None:
        self.mean, self.var, self.count = s["mean"], s["var"], s["count"]


def make_model(obs_dim: int, act_dim: int):
    import torch
    from torch import nn

    def mlp(out):
        layers, d = [], obs_dim
        for h in HIDDEN:
            layers += [nn.Linear(d, h), nn.Tanh()]
            d = h
        layers.append(nn.Linear(d, out))
        return nn.Sequential(*layers)

    class ActorCritic(nn.Module):
        def __init__(self):
            super().__init__()
            self.pi, self.v = mlp(act_dim), mlp(1)
            self.log_std = nn.Parameter(torch.full((act_dim,), -0.5))
            nn.init.orthogonal_(self.pi[-1].weight, 0.01)  # start with small actions
            nn.init.zeros_(self.pi[-1].bias)

        def dist(self, obs):
            return torch.distributions.Normal(self.pi(obs), self.log_std.exp())

    return ActorCritic()


def export_npz(model, rms: RunningMeanStd, version: int) -> bytes:
    arrays = {"version": np.array(version), "log_std": model.log_std.detach().numpy(), "obs_mean": rms.mean, "obs_var": rms.var}
    for name in ("pi", "v"):
        linears = [m for m in getattr(model, name) if hasattr(m, "weight")]
        for i, lin in enumerate(linears):
            arrays[f"{name}.{i}.w"] = lin.weight.detach().numpy()
            arrays[f"{name}.{i}.b"] = lin.bias.detach().numpy()
    buf = io.BytesIO()
    np.savez(buf, **arrays)
    return buf.getvalue()


def gae(rew, val, done, last_val, gamma=0.99, lam=0.95):
    """Advantages and returns of one actor segment. `done` ends an episode after that step."""
    adv = np.zeros_like(rew)
    last = 0.0
    for t in reversed(range(len(rew))):
        next_v = last_val if t == len(rew) - 1 else val[t + 1]
        nonterminal = 1.0 - done[t]
        delta = rew[t] + gamma * next_v * nonterminal - val[t]
        last = delta + gamma * lam * nonterminal * last
        adv[t] = last
    return adv, adv + val


def ppo_update(model, opt, batch: dict, epochs=10, minibatch=4096, clip=0.2, vf_coef=0.5, ent_coef=0.0, max_grad=0.5) -> dict:
    import torch

    obs = torch.as_tensor(batch["obs"])
    act = torch.as_tensor(batch["act"])
    old_logp = torch.as_tensor(batch["logp"])
    adv = torch.as_tensor(batch["adv"])
    ret = torch.as_tensor(batch["ret"])
    adv = (adv - adv.mean()) / (adv.std() + 1e-8)
    n = len(obs)
    stats = {"pi_loss": 0.0, "v_loss": 0.0, "approx_kl": 0.0}
    updates = 0
    for _ in range(epochs):
        for idx in torch.randperm(n).split(minibatch):
            d = model.dist(obs[idx])
            logp = d.log_prob(act[idx]).sum(-1)
            ratio = (logp - old_logp[idx]).exp()
            pi_loss = -torch.min(ratio * adv[idx], ratio.clamp(1 - clip, 1 + clip) * adv[idx]).mean()
            v_loss = ((model.v(obs[idx]).squeeze(-1) - ret[idx]) ** 2).mean()
            loss = pi_loss + vf_coef * v_loss - ent_coef * d.entropy().sum(-1).mean()
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_grad)
            opt.step()
            with torch.no_grad():
                stats["approx_kl"] += float((old_logp[idx] - logp).mean())
            stats["pi_loss"] += pi_loss.item()
            stats["v_loss"] += v_loss.item()
            updates += 1
    return {k: v / updates for k, v in stats.items()}
