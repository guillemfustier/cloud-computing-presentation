"""Evaluate a published policy without exploration noise, and optionally record a video.

  python -m trainer.evaluate                 # latest version, 100 episodes
  python -m trainer.evaluate --version 40 --video /out/v40.mp4

Writes eval/<version>.json to the store. Environment: STORE, G1_DIR (MUJOCO_GL=egl or osmesa
for the video).
"""
import argparse
import logging

import numpy as np

from .g1_reach import G1Reach
from .ppo import NumpyPolicy
from .store import get_json, open_store, put_json

log = logging.getLogger("evaluate")


def evaluate(policy: NumpyPolicy, episodes: int, seed: int = 12345) -> dict:
    env = G1Reach(seed=seed)  # a seed no actor uses: targets the policy has not trained on
    successes, final = [], []
    for _ in range(episodes):
        obs, done = env.reset(), False
        while not done:
            obs, _, done, info = env.step(policy.mean_action(policy.normalize(obs)))
        successes.append(info["success"])
        final.append(env.distance())
    return {
        "version": policy.version,
        "episodes": episodes,
        "success_rate": round(float(np.mean(successes)), 3),
        "median_final_distance_m": round(float(np.median(final)), 4),
    }


def record(policy: NumpyPolicy, path: str, episodes: int = 4, seed: int = 777) -> None:
    import imageio.v2 as imageio
    import mujoco

    env = G1Reach(seed=seed)
    renderer = mujoco.Renderer(env.model, height=480, width=640)
    cam = mujoco.MjvCamera()
    cam.lookat[:] = (0.15, -0.2, 1.05)
    cam.distance, cam.azimuth, cam.elevation = 1.5, 160, -15
    with imageio.get_writer(path, fps=50, codec="libx264", quality=7) as out:
        for _ in range(episodes):
            obs, done = env.reset(), False
            while not done:
                obs, _, done, _ = env.step(policy.mean_action(policy.normalize(obs)))
                renderer.update_scene(env.data, cam)
                out.append_data(renderer.render())


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", type=int, help="policy version (default: the latest)")
    ap.add_argument("--episodes", type=int, default=100)
    ap.add_argument("--video", help="also record a few episodes to this .mp4")
    args = ap.parse_args()

    store = open_store()
    if args.version is None:
        latest = get_json(store, "policy/latest.json")
        if latest is None:
            raise SystemExit("no policy published yet in this STORE")
        key = latest["key"]
    else:
        key = f"policy/{args.version:06d}.npz"
    blob = store.get(key)
    if blob is None:
        raise SystemExit(f"{key} not found in this STORE")
    policy = NumpyPolicy(blob)
    result = evaluate(policy, args.episodes)
    put_json(store, f"eval/{policy.version:06d}.json", result)
    print(result)
    if args.video:
        record(policy, args.video)
        print(f"video: {args.video}")


if __name__ == "__main__":
    main()
