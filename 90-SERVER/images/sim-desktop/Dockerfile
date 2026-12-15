# Session image used by the orchestrator: the demo image (99-CODE-DEMO) plus
#  - opening the world given in SIM_WORLD as soon as the desktop starts
#  - a Zenoh router that asks for a username and password (SIM_ZENOH_USER / SIM_ZENOH_PASSWORD)
#  - ~/workspace, where the orchestrator mounts the user's persistent volume. It exists in the
#    image owned by the user, so Docker gives a new empty volume the same owner.
#  - no way to become root: the base image lets its user run "sudo-root" (real root, no
#    password). Here sudo-root is removed, the user leaves the sudo group, and no program keeps
#    the setuid/setgid bit. ("sudo" in the base image is only fakeroot, which grants nothing.)
#    The orchestrator also starts sessions with no-new-privileges and no capabilities.
#    The base entrypoint used sudo-root to create the gamepad files in /dev/input (its own
#    LD_PRELOAD interposer makes the plain command fail): now they are created without it, in a
#    /dev/input the orchestrator mounts writable.
#
#   docker build -t selkies-ros ../../../99-CODE-DEMO     # once
#   docker build -t sim-desktop:0.5 .
ARG BASE=selkies-ros
FROM ${BASE}

USER root
COPY sim-autostart.sh /usr/local/bin/sim-autostart
COPY sim-autostart.desktop /etc/xdg/autostart/sim-autostart.desktop
COPY sim-zenohd.sh /usr/local/bin/sim-zenohd
COPY sim-zenoh-env.sh /usr/local/lib/sim-zenoh-env.sh
COPY zenohd.conf /etc/supervisor/conf.d/zenohd.conf
RUN chmod 755 /usr/local/bin/sim-autostart /usr/local/bin/sim-zenohd
COPY --chown=1000:1000 workspace-README.txt /home/ubuntu/workspace/README.txt
COPY workspace.bashrc /tmp/workspace.bashrc
RUN cat /tmp/workspace.bashrc >> /home/ubuntu/.bashrc && rm /tmp/workspace.bashrc \
 && ln -s /home/ubuntu/workspace /home/ubuntu/Desktop/workspace \
 && chown -h 1000:1000 /home/ubuntu/Desktop/workspace
RUN sed -i '0,/^set -e$/s##set -e\nsource /usr/local/lib/sim-zenoh-env.sh#' /etc/entrypoint.sh \
 && grep -q '^source /usr/local/lib/sim-zenoh-env.sh' /etc/entrypoint.sh \
 && sed -i -E 's#^(touch|chmod 777) /dev/input/#LD_PRELOAD= \1 /dev/input/#' /etc/entrypoint.sh \
 && grep -q "^LD_PRELOAD= touch /dev/input/" /etc/entrypoint.sh \
 && rm -f /usr/bin/sudo-root /etc/sudoers.d/* \
 && gpasswd -d ubuntu sudo \
 && find / -xdev -type f \( -perm -4000 -o -perm -2000 \) -exec chmod ug-s {} + \
 && ! find / -xdev -type f \( -perm -4000 -o -perm -2000 \) | grep -q .
USER 1000
