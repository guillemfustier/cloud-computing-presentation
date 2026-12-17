"""Training task: the Unitree G1 reaches a random point with its right hand.

The pelvis is fixed in the air, so the robot cannot fall, and only the seven joints of the right
arm are learned. The other 22 joints keep their position actuators at the standing pose.
The model is the G1 of MuJoCo Menagerie, read from G1_DIR (the Docker image downloads it).
"""
import os
import re
from pathlib import Path

import mujoco
import numpy as np

ARM = [
    "right_shoulder_pitch_joint",
    "right_shoulder_roll_joint",
    "right_shoulder_yaw_joint",
    "right_elbow_joint",
    "right_wrist_roll_joint",
    "right_wrist_pitch_joint",
    "right_wrist_yaw_joint",
]

CONTROL_HZ = 50  # the policy acts 50 times per second; MuJoCo steps every 2 ms in between
EPISODE_STEPS = 150  # 3 s per episode
SUCCESS_M = 0.05  # the hand is within 5 cm of the target

OBS_DIM = 7 + 7 + 3 + 3 + 3
ACT_DIM = len(ARM)


def build_model(g1_dir: str | Path) -> mujoco.MjModel:
    """Menagerie's g1.xml with the pelvis fixed, a hand site, a floor and the target ball."""
    g1_dir = Path(g1_dir).resolve()
    xml = (g1_dir / "g1.xml").read_text()
    xml = xml.replace('meshdir="assets"', f'meshdir="{g1_dir / "assets"}"')
    # No free joint: the pelvis is welded to the world where the file puts it (0.793 m high)
    xml, n = re.subn(r"\s*<freejoint[^>]*/>", "", xml, count=1)
    assert n == 1, "g1.xml has no free joint: is it Menagerie's model?"
    # Its keyframes include the 7 values of the free joint, so they no longer fit
    xml = re.sub(r"<keyframe>.*?</keyframe>", "", xml, flags=re.S)
    # A site in the palm of the right hand, to measure the distance to the target
    xml, n = re.subn(
        r'(<geom[^>]*mesh="right_rubber_hand"/>)',
        r'\1<site name="right_hand" pos="0.11 -0.003 0" size="0.01"/>',
        xml,
        count=1,
    )
    assert n == 1, "right_rubber_hand not found in g1.xml"
    extra = """
    <light pos="1 0 3.5" dir="0 0 -1" directional="true"/>
    <geom name="floor" size="0 0 0.05" type="plane" rgba="0.2 0.3 0.4 1"/>
    <body name="target" mocap="true" pos="0.3 -0.3 1.0">
      <geom type="sphere" size="0.03" rgba="1 0.2 0.2 0.7" contype="0" conaffinity="0"/>
    </body>
  </worldbody>"""
    xml = xml.replace("</worldbody>", extra, 1)
    return mujoco.MjModel.from_xml_string(xml)


class G1Reach:
    """Gym-like environment without the gymnasium dependency: reset() and step(action)."""

    def __init__(self, g1_dir: str | Path | None = None, seed: int = 0, model: mujoco.MjModel | None = None):
        self.model = model if model is not None else build_model(g1_dir or os.environ["G1_DIR"])
        self.data = mujoco.MjData(self.model)
        m = self.model
        self.substeps = round(1 / (CONTROL_HZ * m.opt.timestep))
        self.rng = np.random.default_rng(seed)
        self.qadr = np.array([m.jnt_qposadr[m.joint(j).id] for j in ARM])
        self.vadr = np.array([m.jnt_dofadr[m.joint(j).id] for j in ARM])
        self.act_ids = np.array([m.actuator(j).id for j in ARM])
        lo, hi = m.jnt_range[[m.joint(j).id for j in ARM]].T
        self.mid, self.half = (lo + hi) / 2, (hi - lo) / 2
        self.hand = m.site("right_hand").id
        self.target_mocap = m.body_mocapid[m.body("target").id]
        self.shoulder = m.body("right_shoulder_pitch_link").id
        self.targets = self._reachable_targets(2000)
        self.t = 0

    def _reachable_targets(self, n: int) -> np.ndarray:
        """Hand positions of random arm poses that do not touch the body: every target can be reached."""
        d = mujoco.MjData(self.model)
        out = []
        while len(out) < n:
            d.qpos[:] = self.model.qpos0
            d.qpos[self.qadr] = self.mid + self.half * self.rng.uniform(-0.7, 0.7, ACT_DIM)
            mujoco.mj_forward(self.model, d)
            p = d.site_xpos[self.hand].copy()
            # In front of the robot, above the knees and with the arm touching nothing
            if p[0] > 0.12 and p[2] > 0.75 and d.ncon == 0:
                out.append(p)
        return np.array(out)

    def reset(self) -> np.ndarray:
        mujoco.mj_resetData(self.model, self.data)
        self.data.ctrl[:] = 0  # standing pose for every position actuator
        self.data.mocap_pos[self.target_mocap] = self.targets[self.rng.integers(len(self.targets))]
        mujoco.mj_forward(self.model, self.data)
        self.t = 0
        return self._obs()

    def _obs(self) -> np.ndarray:
        d = self.data
        hand = d.site_xpos[self.hand]
        target = d.mocap_pos[self.target_mocap]
        origin = d.xpos[self.shoulder]
        return np.concatenate([
            (d.qpos[self.qadr] - self.mid) / self.half,
            d.qvel[self.vadr] * 0.1,
            hand - origin,
            target - origin,
            target - hand,
        ]).astype(np.float32)

    def distance(self) -> float:
        return float(np.linalg.norm(self.data.mocap_pos[self.target_mocap] - self.data.site_xpos[self.hand]))

    def step(self, action: np.ndarray) -> tuple[np.ndarray, float, bool, dict]:
        a = np.clip(action, -1.0, 1.0)
        # The action is the target angle of each arm joint, inside its range
        self.data.ctrl[self.act_ids] = self.mid + self.half * a
        mujoco.mj_step(self.model, self.data, nstep=self.substeps)
        self.t += 1
        dist = self.distance()
        # Getting closer always pays, and the last centimetres pay much more (smooth, no jump at 5 cm)
        reward = -dist + (1.0 - np.tanh(dist / 0.05)) - 0.01 * float(a @ a)
        done = self.t >= EPISODE_STEPS
        info = {"success": dist < SUCCESS_M} if done else {}
        return self._obs(), reward, done, info
