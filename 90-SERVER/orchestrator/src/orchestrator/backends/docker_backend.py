"""Runs each session as a Docker container on this machine (same idea as 99-CODE-DEMO/run.sh)."""
import io
import logging
import os
import re
import tarfile
import time

import docker

from docker.errors import APIError, ImageNotFound, NotFound
from docker.types import DeviceRequest

from ..catalog import Environment
from ..config import Settings
from .base import (
    LABEL_ENV,
    LABEL_MANAGED,
    LABEL_NODE,
    LABEL_SESSION,
    LABEL_USER,
    LABEL_WORKSPACE,
    LOCAL_NODE,
    ContainerState,
    Endpoints,
    GpuInfo,
    LaunchSpec,
    Probe,
    container_name,
)

log = logging.getLogger(__name__)

RTC_CONFIG_PATH = "/tmp/rtc.json"


def _tar_file(name: str, content: str, uid: int = 1000) -> bytes:
    """One file owned by the desktop user and readable only by it, as put_archive wants it."""
    data = content.encode()
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.uid, info.gid, info.mtime = len(data), 0o600, uid, uid, int(time.time())
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()

# One look inside a session. Prints:
#   alive|dead|none   the process in $P (passed by env, so this shell's own command line does not match)
#   desktop <n>       connections to the desktop (nginx, 8080) from outside the container: browsers
#                     come through the proxy on a long-lived WebSocket. (Selkies' own connections to
#                     its signalling, 8081, are always there, so they cannot tell.)
#   ros <n>           connections to the Zenoh router (7447) from outside the container
#   memory.events     of the container's cgroup (oom_kill counter)
_PROBE_SH = r"""
if [ -z "$P" ]; then echo none; elif pgrep -f -- "$P" >/dev/null; then echo alive; else echo dead; fi
own=" $(hostname -i 2>/dev/null) "
outside() {
  ss -Htn state established "( sport = :$1 )" 2>/dev/null | awk '{print $4}' | sed -E 's/^\[?(::ffff:)?//; s/\]?:[0-9]+$//' \
    | grep -vE '^(127\.|::1$)' | while read ip; do case "$own" in *" $ip "*) ;; *) echo "$ip";; esac; done | wc -l
}
echo desktop $(outside 8080)
echo ros $(outside 7447)
cat /sys/fs/cgroup/memory.events 2>/dev/null
"""

# Selkies answers on 8080 inside the container (plain HTTP: TLS ends at the proxy);
# 401 means nginx is up and asking for the login the proxy sends
_READY_CMD = ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "http://localhost:8080/"]


class DockerBackend:
    def __init__(self, settings: Settings):
        self.client = docker.from_env()
        self.s = settings
        self._nvml = _Nvml()
        self._images: dict[str, tuple[float, bool]] = {}  # image -> (checked at, present)
        if settings.publish_host:
            self._ensure_sessions_network()  # node agent: no compose stack creates it there
        elif not settings.turn_secret:
            log.warning("SIM_TURN_SECRET is empty: desktops will have no TURN server and video may not connect")

    def _ensure_sessions_network(self) -> None:
        """Same network as the main server's compose.yaml: fixed bridge name for the egress rules."""
        try:
            self.client.networks.get(self.s.sessions_network)
        except NotFound:
            ipam = docker.types.IPAMConfig(pool_configs=[docker.types.IPAMPool(subnet="172.30.0.0/16")])
            self.client.networks.create(self.s.sessions_network, driver="bridge", ipam=ipam, options={"com.docker.network.bridge.name": "sim-sessions0"})
            log.info("created network %s", self.s.sessions_network)

    def start(self, spec: LaunchSpec) -> str:
        env = spec.environment
        rt = env.runtime
        s = self.s
        environment = {"TZ": s.timezone, **rt.env, **spec.extra_env}
        ports: dict[str, tuple[str, None]] = {}

        if rt.profile == "selkies":
            zenoh_auth = (
                f'transport/auth/usrpwd/user="{spec.zenoh_user}";'
                f'transport/auth/usrpwd/password="{spec.zenoh_password}"'
            )
            environment.update(
                {
                    # Desktop: plain HTTP behind the proxy, with Selkies' own login kept on
                    "PASSWD": spec.password,
                    "SELKIES_ENABLE_HTTPS": "false",
                    "SELKIES_ENABLE_BASIC_AUTH": "true",
                    "DISPLAY_SIZEW": str(s.desktop_width),
                    "DISPLAY_SIZEH": str(s.desktop_height),
                    # TURN servers come in /tmp/rtc.json (ice.py, written below before the start).
                    # Without the file Selkies falls back to the shared coturn with these. Either
                    # way it does not start a TURN server of its own.
                    "SELKIES_RTC_CONFIG_JSON": RTC_CONFIG_PATH,
                    "SELKIES_TURN_HOST": spec.public_host,
                    "SELKIES_TURN_PORT": str(s.turn_port),
                    "SELKIES_TURN_PROTOCOL": s.turn_protocol,
                    "SELKIES_TURN_SHARED_SECRET": s.turn_secret or "none",
                    # Zenoh: the session's router asks for this login, and the nodes inside use it
                    "SIM_ZENOH_USER": spec.zenoh_user,
                    "SIM_ZENOH_PASSWORD": spec.zenoh_password,
                    "ZENOH_CONFIG_OVERRIDE": zenoh_auth,
                }
            )
            if rt.world:
                environment["SIM_WORLD"] = rt.world
            if s.publish_host:
                # GPU node of another machine: the main server's proxy reaches the desktop and
                # Zenoh on ports Docker picks, only on this address (e.g. the Tailscale one)
                ports = {"8080/tcp": (s.publish_host, None), "7447/tcp": (s.publish_host, None)}

        # Every session on the sessions network, also those without a desktop: the egress firewall
        # only covers that network (on the default bridge a session could reach anything)
        network = s.sessions_network
        container = self.client.containers.create(
            rt.image,
            command=spec.command or rt.command,
            name=container_name(spec.session_id),
            detach=True,
            labels={
                LABEL_MANAGED: "true",
                LABEL_SESSION: spec.session_id,
                LABEL_USER: spec.user_id,
                LABEL_ENV: env.id,
                LABEL_NODE: s.node_name,
            },
            environment=environment,
            ports=ports,
            network=network,
            volumes={spec.workspace_volume: {"bind": rt.workspace_path, "mode": "rw"}} if spec.workspace_volume else None,
            shm_size=rt.shm_size,
            mem_limit=f"{spec.memory_mb}m",
            nano_cpus=int(spec.cpus * 1e9),
            device_requests=[DeviceRequest(count=1, capabilities=[["gpu"]])] if rt.gpu else None,
            # The user is not root and cannot become root (sim-desktop image): no capabilities and
            # no setuid, as a second barrier. Few processes, so a fork bomb stays in the session.
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            pids_limit=s.session_pids_limit,
            # Selkies creates its gamepad devices here (it used to do it as root)
            tmpfs={"/dev/input": "mode=1777,size=64k"},
        )
        try:
            if rt.profile == "selkies" and spec.rtc_config:
                container.put_archive(os.path.dirname(RTC_CONFIG_PATH), _tar_file(os.path.basename(RTC_CONFIG_PATH), spec.rtc_config))
            container.start()
        except Exception:
            container.remove(force=True)
            raise
        return container.id

    def state(self, container_id: str) -> ContainerState:
        try:
            c = self.client.containers.get(container_id)
        except NotFound:
            return "missing"
        return "running" if c.status in ("created", "running", "restarting") else "exited"

    def exit_code(self, container_id: str) -> int | None:
        try:
            c = self.client.containers.get(container_id)
        except NotFound:
            return None
        if c.status in ("created", "running", "restarting"):
            return None
        return c.attrs.get("State", {}).get("ExitCode")

    def ready(self, container_id: str, environment: Environment) -> bool:
        if environment.runtime.profile != "selkies":
            return self.state(container_id) == "running"
        try:
            c = self.client.containers.get(container_id)
            if c.status != "running":
                return False
            result = c.exec_run(_READY_CMD)
        except (NotFound, APIError):
            return False
        return result.exit_code == 0 and result.output.decode().strip() in ("200", "401")

    def probe(self, container_id: str, process: str | None) -> Probe | None:
        try:
            c = self.client.containers.get(container_id)
            if c.status != "running":
                return None
            result = c.exec_run(["sh", "-c", _PROBE_SH], environment={"P": process or ""})
        except (NotFound, APIError):
            return None
        lines = result.output.decode(errors="replace").split("\n")
        first = lines[0].strip()
        if first not in ("alive", "dead", "none"):
            return None
        values = {}
        for line in lines[1:]:
            parts = line.split()
            if len(parts) == 2 and parts[1].isdigit():
                values[parts[0]] = int(parts[1])
        return Probe(
            process_alive=None if first == "none" else first == "alive",
            oom_kills=values.get("oom_kill", 0),
            desktop_connected=values.get("desktop", 0) > 0,
            ros_connections=values.get("ros", 0),
            gpu_busy=c.id in (_try(lambda: self._nvml.busy_containers(self.s.gpu_busy_threshold_pct, self.s.gpu_busy_window_s)) or set()),
        )

    def stop(self, container_id: str) -> None:
        try:
            c = self.client.containers.get(container_id)
        except NotFound:
            return
        try:
            c.stop(timeout=10)
        except APIError as e:
            log.warning("stop %s: %s", container_id[:12], e)
        try:
            c.remove(force=True)
        except NotFound:
            pass

    def managed_containers(self) -> dict[str, str]:
        found = self.client.containers.list(all=True, filters={"label": f"{LABEL_MANAGED}=true"})
        # Only this node's: on a shared Docker (tests) another node's containers are not orphans
        return {c.id: c.labels.get(LABEL_SESSION, "") for c in found if c.labels.get(LABEL_NODE, LOCAL_NODE) == self.s.node_name}

    def endpoints(self, container_id: str) -> Endpoints | None:
        try:
            c = self.client.containers.get(container_id)
        except NotFound:
            return None
        if not self.s.publish_host:
            name = c.name  # same Docker network as the proxy
            return Endpoints(f"http://{name}:8080", f"{name}:7447")
        published = (c.attrs.get("NetworkSettings") or {}).get("Ports") or {}
        try:
            desktop = published["8080/tcp"][0]["HostPort"]
            zenoh = published["7447/tcp"][0]["HostPort"]
        except (KeyError, IndexError, TypeError):
            return None  # not started yet
        return Endpoints(f"http://{self.s.publish_host}:{desktop}", f"{self.s.publish_host}:{zenoh}")

    def gpus(self) -> list[GpuInfo]:
        return self._nvml.gpus()

    def session_vram(self) -> dict[str, int]:
        mine = set(self.managed_containers())
        return {cid: mb for cid, mb in self._nvml.vram_by_container().items() if cid in mine}

    def image_available(self, image: str) -> bool:
        checked = self._images.get(image)
        if checked and time.monotonic() - checked[0] < 30:
            return checked[1]
        try:
            self.client.images.get(image)
            present = True
        except ImageNotFound:
            present = False
        except APIError as e:
            log.warning("checking image %s: %s", image, e)
            return True  # do not hide environments because Docker hiccuped
        self._images[image] = (time.monotonic(), present)
        return present

    def ensure_volume(self, name: str, user_id: str) -> None:
        try:
            self.client.volumes.get(name)
        except NotFound:
            self.client.volumes.create(name, labels={LABEL_MANAGED: "true", LABEL_WORKSPACE: "true", LABEL_USER: user_id})

    def delete_volume(self, name: str) -> bool:
        try:
            self.client.volumes.get(name).remove(force=True)
            return True
        except NotFound:
            return False

    def measure_workspace(self, container_id: str, path: str) -> int | None:
        try:
            c = self.client.containers.get(container_id)
            if c.status != "running":
                return None
            result = c.exec_run(["timeout", "30", "du", "-sm", path])
        except (NotFound, APIError):
            return None
        first = result.output.decode(errors="replace").split()
        return int(first[0]) if result.exit_code == 0 and first and first[0].isdigit() else None


def _try(f):
    try:
        return f()
    except Exception:
        return None


_CONTAINER_ID = re.compile(r"[0-9a-f]{64}")


def _container_of(pid: int) -> str | None:
    """Id of the container a host PID runs in (from its cgroup), None if not in one or gone."""
    try:
        with open(f"/proc/{pid}/cgroup") as f:
            m = _CONTAINER_ID.search(f.read())
    except OSError:
        return None
    return m.group(0) if m else None


class _Nvml:
    """GPU state through NVML. Returns [] if there is no NVIDIA driver visible."""

    def __init__(self):
        self.ok = False
        self._busy: tuple[float, set[str]] = (0.0, set())  # (looked at, monotonic), container ids
        try:
            import pynvml

            pynvml.nvmlInit()
            self.nv = pynvml
            self.ok = True
        except Exception as e:  # driver not visible from this container, etc.
            log.warning("NVML not available, GPU admission disabled: %s", e)

    def gpus(self) -> list[GpuInfo]:
        if not self.ok:
            return []
        nv = self.nv
        out = []
        for i in range(nv.nvmlDeviceGetCount()):
            h = nv.nvmlDeviceGetHandleByIndex(i)
            mem = nv.nvmlDeviceGetMemoryInfo(h)
            name = nv.nvmlDeviceGetName(h)
            out.append(
                GpuInfo(
                    index=i,
                    name=name.decode() if isinstance(name, bytes) else name,
                    vram_total_mb=mem.total // 2**20,
                    vram_free_mb=mem.free // 2**20,
                    utilization_pct=float(nv.nvmlDeviceGetUtilizationRates(h).gpu),
                    temperature_c=_try(lambda: float(nv.nvmlDeviceGetTemperature(h, nv.NVML_TEMPERATURE_GPU))),
                    power_w=_try(lambda: nv.nvmlDeviceGetPowerUsage(h) / 1000),
                    power_limit_w=_try(lambda: nv.nvmlDeviceGetEnforcedPowerLimit(h) / 1000),
                    encoder_pct=_try(lambda: float(nv.nvmlDeviceGetEncoderUtilization(h)[0])),
                    decoder_pct=_try(lambda: float(nv.nvmlDeviceGetDecoderUtilization(h)[0])),
                )
            )
        return out

    def vram_by_container(self) -> dict[str, int]:
        """GPU memory per container, from the GPU's process list. NVML gives host PIDs, so this
        needs the host's process table (pid: host in compose.yaml); without it, returns {}."""
        if not self.ok:
            return {}
        nv = self.nv
        per_pid: dict[int, int] = {}
        for i in range(nv.nvmlDeviceGetCount()):
            h = nv.nvmlDeviceGetHandleByIndex(i)
            for getter in (nv.nvmlDeviceGetGraphicsRunningProcesses, nv.nvmlDeviceGetComputeRunningProcesses):
                for p in _try(lambda: getter(h)) or []:
                    if p.usedGpuMemory:
                        per_pid[p.pid] = max(per_pid.get(p.pid, 0), p.usedGpuMemory)
        out: dict[str, int] = {}
        for pid, used in per_pid.items():
            cid = _container_of(pid)
            if cid:
                out[cid] = out.get(cid, 0) + used // 2**20
        return out

    def busy_containers(self, threshold_pct: float, window_s: float) -> set[str]:
        """Containers with a compute process (CUDA: PyTorch...) that kept the GPU's SMs at least
        threshold_pct busy within the last window_s seconds. Graphics processes (the desktop,
        Gazebo) are left out, and so is a compute process that only holds memory (an idle
        notebook kernel with a model loaded). Where the GPU gives no per-process utilization,
        any compute process counts as busy. Needs pid: host like vram_by_container.
        Cached for a few seconds: probes of several sessions in one pass share one look."""
        if not self.ok:
            return set()
        at, cached = self._busy
        if time.monotonic() - at < 5:
            return cached
        nv = self.nv
        since_us = int((time.time() - window_s) * 1_000_000)
        pids: set[int] = set()
        for i in range(nv.nvmlDeviceGetCount()):
            h = nv.nvmlDeviceGetHandleByIndex(i)
            compute = {p.pid for p in _try(lambda: nv.nvmlDeviceGetComputeRunningProcesses(h)) or []}
            if not compute:
                continue
            try:
                samples = nv.nvmlDeviceGetProcessUtilization(h, since_us)
            except nv.NVMLError as e:
                if getattr(e, "value", None) != nv.NVML_ERROR_NOT_FOUND:  # not supported: be generous
                    pids |= compute
                continue  # NOT_FOUND: no samples in the window, nothing computed
            pids |= {s.pid for s in samples if s.pid in compute and s.smUtil >= threshold_pct}
        busy = {cid for pid in pids if (cid := _container_of(pid))}
        self._busy = (time.monotonic(), busy)
        return busy
