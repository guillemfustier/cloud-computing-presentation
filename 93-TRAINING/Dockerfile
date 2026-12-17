# One image for the three roles: learner, actor and evaluate (the command picks the role).
# No GPU and no desktop: MuJoCo and PyTorch on CPU. About 2.4 GB (PyTorch is most of it), against 18 GB of sim-desktop.
FROM python:3.12-slim-bookworm

# libosmesa6: MuJoCo renders the evaluation videos in software (MUJOCO_GL=osmesa), without a GPU
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates libosmesa6 \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
      --extra-index-url https://download.pytorch.org/whl/cpu \
      torch==2.16.0+cpu mujoco==4.2.0 numpy==2.5.5 boto3==1.45.2 imageio==2.38.2 imageio-ffmpeg==0.8.2

# Unitree G1 of MuJoCo Menagerie, pinned to one commit (it is not copied into this repository)
ARG MENAGERIE_COMMIT=c78175e250ba36b0c131b8886bdce64eb77bb22a
RUN mkdir -p /opt/menagerie \
 && curl -fsSL https://codeload.github.com/google-deepmind/mujoco_menagerie/tar.gz/${MENAGERIE_COMMIT} \
    | tar -xz -C /opt/menagerie --strip-components=1 mujoco_menagerie-${MENAGERIE_COMMIT}/unitree_g1

COPY trainer /opt/training/trainer

ENV G1_DIR=/opt/menagerie/unitree_g1 \
    PYTHONPATH=/opt/training \
    PYTHONUNBUFFERED=1 \
    MUJOCO_GL=osmesa \
    OMP_NUM_THREADS=1

# Same rules as the session images: not root
RUN useradd --uid 1000 --create-home trainer
USER 1000
WORKDIR /home/trainer
CMD ["python", "-m", "trainer.actor"]
