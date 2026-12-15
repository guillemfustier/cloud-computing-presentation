# Selkies desktop (WebRTC, NVIDIA GPU) + ROS 2 Jazzy + Gazebo Harmonic + Stonefish + Zenoh
# Base: official Selkies image on Ubuntu 24.04 (Jazzy only has packages for 24.04), pinned by
# digest so a rebuild gets the same base. To update: docker buildx imagetools inspect <image>
FROM ghcr.io/selkies-project/nvidia-egl-desktop:24.04@sha256:7e9f85c6839a6156dcfd9b529a82b33c881949003346c92b938dba6aadcfb3cc

USER root
ENV DEBIAN_FRONTEND=noninteractive

# Official ROS 2 repository (ros2-apt-source package, pinned) + ROS base, Gazebo, bridge, Zenoh
# and RViz. The ROS repository only keeps the latest build of each package, so those are whatever
# is current when the image is built: the built image tag is what pins them.
ARG ROS_APT_SOURCE_VERSION=1.3.0
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
 && VER=${ROS_APT_SOURCE_VERSION} \
 && curl -fsSL -o /tmp/ros2-apt-source.deb \
      "https://github.com/ros-infrastructure/ros-apt-source/releases/download/${VER}/ros2-apt-source_${VER}.noble_all.deb" \
 && apt-get install -y /tmp/ros2-apt-source.deb && rm /tmp/ros2-apt-source.deb \
 && apt-get update && apt-get install -y --no-install-recommends \
      ros-jazzy-ros-base ros-jazzy-ros-gz ros-jazzy-rmw-zenoh-cpp \
      ros-jazzy-rviz2 ros-jazzy-teleop-twist-keyboard \
 && rm -rf /var/lib/apt/lists/*

ENV RMW_IMPLEMENTATION=rmw_zenoh_cpp

# Stonefish (underwater simulator) and its ROS 2 interface, compiled here: there are no packages.
# Pinned to the commits of version 1.6.0 the mussel farm was made with; both must match.
# stonefish/ has two patches (a random crash when loading under VirtualGL, and a compile error in
# stonefish_ros2) and the BlueROV2 nodes (sensors, gamepad).
ARG STONEFISH_COMMIT=09208f9
ARG STONEFISH_ROS2_COMMIT=6646e7a
COPY stonefish/ /opt/stonefish_ws/src/
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential cmake git python3-colcon-common-extensions \
      libglm-dev libsdl2-dev libfreetype-dev libpcl-dev python3-tk \
      ros-jazzy-pcl-conversions ros-jazzy-image-transport \
 && rm -rf /var/lib/apt/lists/* \
 && git clone -q https://github.com/patrykcieslak/stonefish.git /tmp/stonefish \
 && git -C /tmp/stonefish checkout -q ${STONEFISH_COMMIT} \
 && git -C /tmp/stonefish apply /opt/stonefish_ws/src/stonefish-virtualgl-loading.patch \
 && cmake -S /tmp/stonefish -B /tmp/stonefish/build -DCMAKE_BUILD_TYPE=Release \
 && cmake --build /tmp/stonefish/build -j"$(nproc)" \
 && cmake --install /tmp/stonefish/build && ldconfig && rm -rf /tmp/stonefish \
 && cd /opt/stonefish_ws \
 && git clone -q https://github.com/patrykcieslak/stonefish_ros2.git src/stonefish_ros2 \
 && git -C src/stonefish_ros2 checkout -q ${STONEFISH_ROS2_COMMIT} \
 && git -C src/stonefish_ros2 apply /opt/stonefish_ws/src/stonefish_ros2-event-stamp.patch \
 && . /opt/ros/jazzy/setup.sh \
 && colcon build --merge-install --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
 && rm -rf build log src

# Worlds: the Gazebo Harmonic examples + one bridge.yaml per world. The Stonefish ones have a
# stonefish.launch.py (and their scenarios and meshes) instead of world.sdf and bridge.yaml.
COPY worlds/ /opt/worlds/
RUN GZW=/opt/ros/jazzy/opt/gz_sim_vendor/share/gz/gz-sim8/worlds \
 && for w in /opt/worlds/*/; do n=$(basename "$w"); [ -f "$w/world.sdf" ] || [ -f "$w/stonefish.launch.py" ] || cp "$GZW/$n.sdf" "$w/world.sdf"; done

# World launcher, and Zenoh router started by supervisord when the container starts
COPY sim.sh /usr/local/bin/sim
COPY zenohd.conf /etc/supervisor/conf.d/zenohd.conf
RUN chmod 755 /usr/local/bin/sim

# Desktop shortcuts and ROS environment in every terminal
COPY --chown=1000:1000 desktop/ /home/ubuntu/Desktop/
RUN chmod 755 /home/ubuntu/Desktop/*.desktop \
 && echo 'source /opt/ros/jazzy/setup.bash' >> /home/ubuntu/.bashrc \
 && echo 'source /opt/stonefish_ws/install/local_setup.bash' >> /home/ubuntu/.bashrc

USER 1000
