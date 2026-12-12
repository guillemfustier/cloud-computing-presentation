#!/bin/bash
# Zenoh router of the session (rmw_zenohd), started by supervisord.
# With SIM_ZENOH_USER / SIM_ZENOH_PASSWORD set, every connection must log in with them: the
# user's laptop and also the nodes inside this session (the orchestrator gives them the same
# credentials through ZENOH_CONFIG_OVERRIDE in the container environment).
source /opt/ros/jazzy/setup.bash
source /usr/local/lib/sim-zenoh-env.sh
exec ros2 run rmw_zenoh_cpp rmw_zenohd
