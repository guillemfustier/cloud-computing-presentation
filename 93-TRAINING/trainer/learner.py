"""Learner: waits for enough experience of the current policy, trains PPO and publishes the
next version. Everything goes through the store, under the job's prefix:

  config.json                  what the actors need (steps per segment)
  policy/latest.json           {"version": k, "key": "policy/00000k.npz"}
  policy/00000k.npz            weights and observation normalisation of version k
  rollouts/00000k/<actor>-<n>-<steps>.npz   experience made with version k
  checkpoint.pt                everything needed to continue after a stop
  metrics.json                 one row per iteration
  status.json                  {"state": "running" | "evaluating" | "done"}
  result.json, video.mp4       evaluation of the final policy (written before "done")

On SIGTERM it saves a checkpoint and exits with code 0: started again with the same STORE, it
continues where it was (this is what makes the job preemptible).
Environment: STORE, TOTAL_STEPS, BATCH_STEPS, SEGMENT_STEPS, LR, MAX_LAG (0: strictly on-policy),
EVAL_EPISODES (100), EVAL_VIDEO (1: record video.mp4 at the end).
"""
import io
import logging
import os
import signal
import time

import numpy as np

from .g1_reach import ACT_DIM, OBS_DIM
from .ppo import RunningMeanStd, export_npz, gae, make_model, ppo_update
from .store import get_json, open_store, put_json

log = logging.getLogger("learner")


def _steps_of(key: str) -> int:
    return int(key.rsplit("-", 1)[1].removesuffix(".npz"))


def _version_of(key: str) -> int:
    return int(key.split("/")[1])


def _actor_of(key: str) -> str:
    return key.rsplit("/", 1)[1].rsplit("-", 2)[0]


class Learner:
    def __init__(self, store, total_steps: int, batch_steps: int, segment_steps: int, lr: float, max_lag: int = 0):
        import torch

        torch.set_num_threads(int(os.environ.get("TORCH_THREADS", "4")))
        store.ensure_bucket()
        self.store, self.total, self.batch, self.segment = store, total_steps, batch_steps, segment_steps
        self.max_lag = max_lag
        self.model = make_model(OBS_DIM, ACT_DIM)
        self.opt = torch.optim.Adam(self.model.parameters(), lr=lr)
        self.rms = RunningMeanStd(OBS_DIM)
        self.version, self.env_steps, self.metrics = 0, 0, []
        self.stop = False
        self.resumed = self._load_checkpoint()

    # -------------------------------------------------------------- persistence

    def _load_checkpoint(self) -> bool:
        import torch

        raw = self.store.get("checkpoint.pt")
        if raw is None:
            return False
        ck = torch.load(io.BytesIO(raw), weights_only=False)
        self.model.load_state_dict(ck["model"])
        self.opt.load_state_dict(ck["opt"])
        self.rms.load(ck["rms"])
        self.version, self.env_steps = ck["version"], ck["env_steps"]
        self.metrics = get_json(self.store, "metrics.json") or []
        log.info("resumed from checkpoint: version %d, %d steps", self.version, self.env_steps)
        return True

    def _save_checkpoint(self) -> None:
        import torch

        buf = io.BytesIO()
        torch.save({"model": self.model.state_dict(), "opt": self.opt.state_dict(), "rms": self.rms.state(), "version": self.version, "env_steps": self.env_steps}, buf)
        self.store.put("checkpoint.pt", buf.getvalue())

    def _publish(self) -> None:
        key = f"policy/{self.version:06d}.npz"
        self.store.put(key, export_npz(self.model, self.rms, self.version))
        put_json(self.store, "policy/latest.json", {"version": self.version, "key": key})

    # -------------------------------------------------------------- loop

    def _wait_for_batch(self) -> list[str] | None:
        """Segments of the current version, or up to max_lag versions older, until there are enough.
        Older ones are deleted: they would push the policy back."""
        while not self.stop:
            keys, stale = [], []
            for k in self.store.list("rollouts/"):
                (keys if self.version - _version_of(k) <= self.max_lag else stale).append(k)
            if stale:
                self.store.delete(stale)
            if sum(_steps_of(k) for k in keys) >= self.batch:
                # Just one batch, newest experience first: after a pause the store may hold much
                # more, and a huge batch would change the policy too much in one step
                chosen, n = [], 0
                for k in sorted(keys, key=lambda k: (-_version_of(k), k)):
                    if n >= self.batch:
                        break
                    chosen.append(k)
                    n += _steps_of(k)
                return chosen
            time.sleep(0.1)
        return None

    def run(self) -> None:
        put_json(self.store, "config.json", {"segment_steps": self.segment, "batch_steps": self.batch, "max_lag": self.max_lag})
        put_json(self.store, "status.json", {"state": "running"})
        self._publish()
        t_start = time.time() - (self.metrics[-1]["wall_s"] if self.metrics else 0.0)
        while self.env_steps < self.total and not self.stop:
            t0 = time.perf_counter()
            keys = self._wait_for_batch()
            if keys is None:
                break
            t1 = time.perf_counter()
            segs = [np.load(io.BytesIO(self.store.get(k))) for k in keys]
            parts = {k: [] for k in ("obs", "raw", "act", "logp", "adv", "ret")}
            returns, successes, sim_s = [], [], 0.0
            for s in segs:
                adv, ret = gae(s["rew"], s["val"], s["done"], float(s["last_val"]))
                for k in ("obs", "raw", "act", "logp"):
                    parts[k].append(s[k])
                parts["adv"].append(adv)
                parts["ret"].append(ret)
                returns += s["returns"].tolist()
                successes += s["successes"].tolist()
                sim_s += float(s["sim_s"])
            batch = {k: np.concatenate(v).astype(np.float32) for k, v in parts.items()}
            t2 = time.perf_counter()
            stats = ppo_update(self.model, self.opt, batch)
            self.rms.update(batch["raw"])
            t3 = time.perf_counter()

            n = len(batch["obs"])
            self.env_steps += n
            self.version += 1
            self._publish()
            self.store.delete(keys)
            row = {
                "version": self.version,
                "env_steps": self.env_steps,
                "wall_s": round(time.time() - t_start, 2),
                "iter_s": round(time.perf_counter() - t0, 3),
                "wait_s": round(t1 - t0, 3),
                "load_s": round(t2 - t1, 3),
                "train_s": round(t3 - t2, 3),
                "steps_per_s": round(n / (time.perf_counter() - t0), 1),
                "actors": len({_actor_of(k) for k in keys}),
                "segments": len(keys),
                "lagged_segments": sum(_version_of(k) < self.version - 1 for k in keys),
                "sim_s": round(sim_s, 2),
                "episodes": len(returns),
                "mean_return": round(float(np.mean(returns)), 3) if returns else None,
                "success_rate": round(float(np.mean(successes)), 3) if successes else None,
                **{k: round(v, 5) for k, v in stats.items()},
            }
            self.metrics.append(row)
            put_json(self.store, "metrics.json", self.metrics)
            self._save_checkpoint()
            log.info("v%d steps=%d return=%s success=%s actors=%d %.0f steps/s (wait %.2fs, train %.2fs)",
                     self.version, self.env_steps, row["mean_return"], row["success_rate"], row["actors"], row["steps_per_s"], row["wait_s"], row["train_s"])
        if self.stop:
            self._save_checkpoint()
            log.info("stopped by a signal at version %d: checkpoint saved", self.version)
            return
        # The actors leave now; the learner tests the final policy and records it
        put_json(self.store, "status.json", {"state": "evaluating", "version": self.version, "env_steps": self.env_steps})
        self._final_evaluation()
        put_json(self.store, "status.json", {"state": "done", "version": self.version, "env_steps": self.env_steps})
        log.info("done: %d steps, version %d", self.env_steps, self.version)

    def _final_evaluation(self) -> None:
        """result.json (success on targets it never trained on, no exploration noise) and
        video.mp4, which the platform shows when the job is completed."""
        import tempfile

        from .evaluate import evaluate, record
        from .ppo import NumpyPolicy

        policy = NumpyPolicy(export_npz(self.model, self.rms, self.version))
        result = evaluate(policy, int(os.environ.get("EVAL_EPISODES", "100")))
        result["video"] = False
        if os.environ.get("EVAL_VIDEO", "1") == "1":
            try:
                with tempfile.TemporaryDirectory() as d:
                    path = os.path.join(d, "video.mp4")
                    record(policy, path)
                    with open(path, "rb") as f:
                        self.store.put("video.mp4", f.read())
                result["video"] = True
            except Exception:  # no OpenGL here, for example: the result is still worth having
                log.exception("could not record the video")
        put_json(self.store, "result.json", result)
        log.info("final evaluation: %s", result)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    learner = Learner(
        open_store(),
        total_steps=int(float(os.environ.get("TOTAL_STEPS", "3e6"))),
        batch_steps=int(os.environ.get("BATCH_STEPS", "16384")),
        segment_steps=int(os.environ.get("SEGMENT_STEPS", "1024")),
        lr=float(os.environ.get("LR", "3e-4")),
        max_lag=int(os.environ.get("MAX_LAG", "0")),
    )
    signal.signal(signal.SIGTERM, lambda *_: setattr(learner, "stop", True))
    learner.run()


if __name__ == "__main__":
    main()
