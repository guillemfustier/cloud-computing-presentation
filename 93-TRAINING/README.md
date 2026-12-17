# Distributed training of a robot in the cloud

A Unitree G1 learns to reach a point with its right hand, in MuJoCo, with PPO. The work is split
the way a cloud service would split it:

- **Actors** (one per CPU) simulate episodes with the latest policy and upload the experience.
- **Learner** waits for enough experience, trains the network and publishes the next version.
- **Object store** (RustFS, S3 API) is the only thing they share. Nobody connects to anybody.

```
 actor 1 ─┐                                   ┌─ policy/000042.npz  (weights, published)
 actor 2 ─┼──► rollouts/000042/*.npz ──► learner ──► checkpoint.pt  (to continue after a stop)
 actor N ─┘        (experience)               └─ metrics.json  status.json
                         all of it in s3://training/<job>/
```

It runs two ways: by hand with Docker Compose on one machine (below, "Try it"), or as a
SimCloud service, started from the web console ("From the console").

## From the console

In SimCloud a training is a **job** of the orchestrator: one learner session and N actor
sessions of the environment `g1-reach-training` (kind `training`), without desktop. The
request goes the same way as a desktop session:

```
console (Entrenamientos) → web (91-WEB-POC /api/trainings) → simcloud-api /trainings (owner)
  → orchestrator /v1/jobs → learner + N actor containers ⇄ training store (sim-store, S3)
```

The view lets the user choose actors and steps, follow the learning curve and the speed live,
add or remove actors while it trains, pause (the CPUs are freed, the checkpoint stays) and
resume, and at the end see the evaluation, watch the video and download the model.

On the server: set `SIM_TRAINING_STORE_URL`, `SIM_TRAINING_ACCESS_KEY` and
`SIM_TRAINING_SECRET_KEY` in `90-SERVER/.env`, then

```bash
docker build -t sim-training:0.1 93-TRAINING
cd 90-SERVER && docker compose --profile training up -d
```

and add `g1-reach-training` to `simcloud.trainings.envs` of simcloud-api (it is the default).
Tested end to end on a laptop: launch from the console, 4 → 6 actors while training, pause and
resume from the checkpoint, evaluation, video and model download.

## Why it is built this way

| Decision | Reason |
|---|---|
| MuJoCo, not Stonefish or Gazebo | The G1 simulates about 100 times faster than real time per CPU. Training needs millions of steps |
| Communication through the store | Sessions in SimCloud cannot reach each other (security). The store also lets actors come and go, and survives a learner restart |
| Actors without PyTorch | They only run the network forward, in NumPy. The learner is the only one that needs PyTorch |
| Checkpoint every iteration | `docker compose stop learner` saves it and exits. Started again, it continues from the same version. This is what makes the job preemptible (phase 3) |
| Back-pressure | If a full batch is already waiting (learner busy or stopped), actors wait instead of simulating experience that would be thrown away |
| One batch at a time | After a pause the learner takes one batch, newest first, not everything that piled up |

## Try it

Requirements: Docker with Compose v2, about 3 GB of disk, and a CPU with 8 or more threads for
the numbers below. No GPU.

```bash
cd 93-TRAINING
docker compose build                        # once, about 4 minutes (downloads the G1 model)
docker compose up -d --scale actor=8        # store + learner + 8 actors
docker compose logs -f learner              # one line per version: return, success, steps/s
```

The training stops by itself at `TOTAL_STEPS` (5 million by default, about 10 minutes with 8
actors on a laptop). Then evaluate the last version on 100 new targets and record a video:

```bash
docker compose run --rm evaluate --video /out/g1-reach.mp4    # the video lands in out/
docker compose run --rm --entrypoint python evaluate -m trainer.metrics   # summary
```

The store has a web console at <http://127.0.0.1:9001> (user `simcloud`, password
`change-me-please`, or the values of `S3_ACCESS_KEY`/`S3_SECRET_KEY`): bucket `training` shows
every file of the job.

### Stop and continue (preemption)

```bash
docker compose stop learner     # "checkpoint saved"; the actors wait (back-pressure)
docker compose start learner    # "resumed from checkpoint: version N"
```

### Change the number of actors while it trains

```bash
docker compose up -d --scale actor=2 --no-recreate    # fewer: the training slows down
docker compose up -d --scale actor=8 --no-recreate    # more: they join at the next version
```

### Start a new training

`JOB` names the training. The same name continues it, a new one starts from zero:

```bash
JOB=second-try docker compose up -d --scale actor=8
```

### Clean up

```bash
docker compose down        # keeps the store's volume (trainings and models)
docker compose down -v     # also deletes it
```

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `JOB` | `g1-reach` | Name of the training, folder in the bucket |
| `TOTAL_STEPS` | `5000000` | Steps of experience until the job is done |
| `BATCH_STEPS` | `16384` | Steps per PPO update |
| `MAX_LAG` | `0` | `1` lets the learner use experience one version old (asynchronous, see below) |
| `LEARNER_CPUS` | `4` | CPUs and PyTorch threads of the learner |
| `S3_ACCESS_KEY`, `S3_SECRET_KEY` | see `compose.yaml` | Store credentials: change them outside a laptop |

## Results

Measured on a laptop with 16 threads, everything on the same machine (actors, learner and
store compete for the CPU). On a server the numbers will differ: measure them with
`scripts/scaling.sh`.

**Learning.** With 8 actors and the defaults, 3.5 million steps (about 7 minutes) give 65 %
success while training, with exploration noise. Evaluated without noise on 100 targets it has
never seen: **90 % success, median final distance 3.0 cm**.

**Scaling** (`scripts/scaling.sh`, 600,000 steps each, synchronous):

| Actors | Steps/s | Speed-up | Waiting for experience | Training | Time for 600k steps |
|---|---|---|---|---|---|
| 1 | 3,143 | 1.0× | 4.69 s | 0.41 s | 195 s |
| 2 | 5,343 | 1.7× | 2.53 s | 0.43 s | 114 s |
| 4 | 8,182 | 2.6× | 1.48 s | 0.42 s | 75 s |
| 8 | 10,332 | 3.3× | 1.01 s | 0.48 s | 60 s |

The times are medians per iteration (16,384 steps). Training takes the same with any number of
actors, so it is the part that does not shrink (Amdahl's law): with 8 actors it is already a
third of each iteration. The wait does not shrink as much as it should either, because in
synchronous mode every actor loses the segment it is simulating when a new version comes out.

**Synchronous or asynchronous.** With `MAX_LAG=0` the actors only send experience of the current
version, and what they simulate while the learner trains is lost. With `MAX_LAG=1` it is kept,
and with 8 actors the speed almost doubles (16,400 against 8,800 steps/s, measured without
Docker). But it learns worse: after 5 million steps, 26 % success against 60 % of the
synchronous run at 3 million. Almost every batch then comes from the previous version, and the
policy changes about ten times more per update (approximate KL). More steps per second is not
learning faster, so the default is synchronous.

## Files

| Path | What |
|---|---|
| `trainer/g1_reach.py` | The task: G1 with the pelvis fixed, 7 joints of the right arm, random reachable targets |
| `trainer/actor.py` | Collects experience and uploads it |
| `trainer/learner.py` | PPO updates, publication of versions, checkpoint, metrics |
| `trainer/ppo.py` | The networks (NumPy for the actors, PyTorch for the learner) and PPO |
| `trainer/store.py` | S3 (RustFS) or a local folder, same interface |
| `trainer/evaluate.py` | Success without noise and video |
| `trainer/metrics.py` | Summary or CSV of a training |
| `scripts/scaling.sh` | The scaling test |

MinIO was the first choice for the store, but its image is no longer published on Docker Hub;
RustFS (Apache 2.0) offers the same S3 API.

The G1 model comes from [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie)
(BSD-3-Clause, Unitree Robotics) and is downloaded when the image is built.
