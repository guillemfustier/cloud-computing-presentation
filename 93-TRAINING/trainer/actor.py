"""Actor: simulates episodes with the latest published policy and uploads the experience.

It keeps no state worth saving: if it is stopped, the training only goes slower, and any number
of actors can join or leave at any moment. It ends by itself when the learner marks the job done.
Environment: STORE, G1_DIR, ACTOR_ID (default: host name), SEED.
"""
import io
import logging
import os
import signal
import socket
import time

import numpy as np

from .g1_reach import G1Reach
from .ppo import NumpyPolicy
from .store import get_json, open_store

log = logging.getLogger("actor")


def run(store, actor_id: str, seed: int, stop: list[bool]) -> None:
    env = G1Reach(seed=seed)
    rng = np.random.default_rng(seed + 1)
    policy: NumpyPolicy | None = None
    obs = env.reset()
    ep_ret, seq, dropped = 0.0, 0, 0
    while not stop[0]:
        status = get_json(store, "status.json") or {}
        if status.get("state") in ("evaluating", "done"):
            log.info("training finished: exiting")
            return
        latest = get_json(store, "policy/latest.json")
        config = get_json(store, "config.json")
        if latest is None or config is None:
            time.sleep(0.5)  # the learner has not published anything yet
            continue
        if policy is None or policy.version != latest["version"]:
            policy = NumpyPolicy(store.get(latest["key"]))
        steps = config["segment_steps"]
        # Back-pressure: if this version already has a full batch waiting (the learner is busy or
        # stopped), more experience would be thrown away. Wait instead of simulating for nothing.
        pending = store.list(f"rollouts/{policy.version:06d}/")
        if sum(int(k.rsplit("-", 1)[1].removesuffix(".npz")) for k in pending) >= config.get("batch_steps", float("inf")):
            time.sleep(0.2)
            continue

        buf ={k: [] for k in ("obs", "raw", "act", "logp", "rew", "val", "done")}
        returns, successes = [], []
        t0 = time.perf_counter()
        for _ in range(steps):
            obs_n = policy.normalize(obs)
            a, logp, v = policy.act(obs_n, rng)
            next_obs, r, done, info = env.step(a)
            for k, x in zip(buf, (obs_n, obs, a, logp, r, v, float(done))):
                buf[k].append(x)
            ep_ret += r
            if done:
                returns.append(ep_ret)
                successes.append(info["success"])
                ep_ret = 0.0
                next_obs = env.reset()
            obs = next_obs
        sim_s = time.perf_counter() - t0

        # PPO wants experience of the current policy. Up to max_lag versions old is still accepted
        # (the clipped ratio corrects it); older experience would only make the learning worse.
        now = get_json(store, "policy/latest.json")
        if now is None or now["version"] - policy.version > config.get("max_lag", 0):
            dropped += 1
            log.info("policy moved to v%s while collecting: segment dropped (%d so far)", now and now["version"], dropped)
            continue
        out = io.BytesIO()
        np.savez(
            out,
            **{k: np.asarray(v, dtype=np.float32) for k, v in buf.items()},
            last_val=np.float32(policy.value(policy.normalize(obs))),
            returns=np.asarray(returns, dtype=np.float32),
            successes=np.asarray(successes, dtype=np.float32),
            sim_s=np.float32(sim_s),
        )
        seq += 1
        store.put(f"rollouts/{policy.version:06d}/{actor_id}-{seq:06d}-{steps}.npz", out.getvalue())


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    actor_id = os.environ.get("ACTOR_ID") or socket.gethostname()
    seed = int(os.environ.get("SEED") or abs(hash(actor_id)) % 2**31)
    stop = [False]
    signal.signal(signal.SIGTERM, lambda *_: stop.__setitem__(0, True))
    log.info("actor %s starting (seed %d)", actor_id, seed)
    run(open_store(), actor_id, seed, stop)


if __name__ == "__main__":
    main()
