"""Catalogue of environments: one YAML file per environment in SIM_ENVIRONMENTS_DIR."""
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator


class Resources(BaseModel):
    cpus: float
    memory_mb: int
    vram_mb: int = 0


class Topic(BaseModel):
    name: str
    type: str
    direction: Literal["in", "out"]


class RosInfo(BaseModel):
    distro: str = "jazzy"
    topics: list[Topic] = []


class Runtime(BaseModel):
    """How to run the environment. Never sent to the web platform."""

    image: str
    # "selkies": desktop container from images/sim-desktop (web, Zenoh, TURN ports)
    # "plain":   any image, no ports, ready as soon as it runs (tests, headless jobs later)
    profile: Literal["selkies", "plain"] = "selkies"
    gpu: bool = True
    world: str | None = None
    shm_size: str = "2g"
    env: dict[str, str] = {}
    command: list[str] | None = None
    # Where the user's persistent workspace is mounted (limits.persistent_workspace)
    workspace_path: str = "/home/ubuntu/workspace"
    # Process that must stay alive while the session runs (pgrep -f pattern).
    # Defaults to Gazebo when the environment opens a world.
    watch_process: str | None = None
    # Computing on the GPU (e.g. training a model) counts as use, so the session is not stopped
    # for being idle while nobody looks at it. Only for environments made for long GPU jobs:
    # limits.max_duration_minutes still ends the session.
    gpu_counts_as_activity: bool = False

    def watched_process(self) -> str | None:
        return self.watch_process or ("gz sim" if self.world else None)


class TrainingSpec(BaseModel):
    """kind: training. A training job is one learner session plus N actor sessions of the same
    image, which only talk through the training store (S3). `resources` above is one actor's."""

    learner: Resources
    learner_command: list[str]
    actor_command: list[str]
    default_actors: int = Field(default=4, ge=1)
    max_actors: int = Field(default=8, ge=1)
    default_steps: int = Field(default=3_000_000, ge=1)
    max_steps: int = Field(default=20_000_000, ge=1)
    algorithm: str = "PPO"


class Environment(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    name: str
    description: str = ""
    kind: Literal["desktop", "headless", "training"] = "desktop"
    thumbnail_url: str | None = None
    tags: list[str] = []
    resources: Resources
    # null: the environment has no ROS 2 (no Zenoh endpoint is offered, e.g. geoinformatics)
    ros: RosInfo | None = RosInfo()
    runtime: Runtime
    training: TrainingSpec | None = None

    @model_validator(mode="after")
    def _training_needs_spec(self):
        if (self.kind == "training") != (self.training is not None):
            raise ValueError("kind: training and the training section go together")
        return self

    def public(self) -> dict:
        # The commands are how the server runs it, not something the platform needs
        return self.model_dump(exclude={"runtime": True, "training": {"learner_command", "actor_command"}})


class Catalog:
    def __init__(self, directory: Path):
        self.directory = directory
        self._envs: dict[str, Environment] = {}
        self.reload()

    def reload(self) -> None:
        envs: dict[str, Environment] = {}
        for path in sorted(self.directory.glob("*.yaml")):
            with open(path) as f:
                env = Environment.model_validate(yaml.safe_load(f))
            if env.id in envs:
                raise ValueError(f"Duplicate environment id {env.id!r} in {path}")
            envs[env.id] = env
        self._envs = envs

    def all(self) -> list[Environment]:
        return list(self._envs.values())

    def get(self, env_id: str) -> Environment | None:
        return self._envs.get(env_id)
