"""python3 -m pytest 99-CODE-DEMO/stonefish/bluerov_sim_nodes/test   (needs no ROS)"""
import socket
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import rov_teleop as t  # noqa: E402


def cmd(**k):
    return {**t.IDLE, **k}


def test_mix_matches_the_movements_measured_in_the_simulator():
    assert t.mix(cmd(forward=1), 0.4) == [0.4, 0.4, -0.4, -0.4, 0, 0, 0, 0]
    assert t.mix(cmd(right=-1), 0.4) == [0.4, -0.4, 0.4, -0.4, 0, 0, 0, 0]
    assert t.mix(cmd(turn=-1), 0.4) == [0.4, -0.4, -0.4, 0.4, 0, 0, 0, 0]
    assert t.mix(cmd(up=-1), 0.4) == [0, 0, 0, 0, -0.4, -0.4, -0.4, -0.4]


def test_mix_never_goes_over_the_gain():
    assert max(abs(v) for v in t.mix(cmd(forward=1, right=1, turn=1, up=1), 0.6)) <= 0.6


def test_pad_at_rest_and_after_connecting_is_idle():
    assert not any(t.pad_command({}).values())
    assert not any(t.pad_command({n: 0 for n in range(8)}).values())  # what Selkies sends first
    assert not any(t.pad_command({0: 2000, 1: -2000, 2: -32767, 5: -32767}).values())


def test_pad_directions():
    assert t.pad_command({1: -32767})['forward'] == 1
    assert t.pad_command({0: 32767})['right'] == 1
    assert t.pad_command({3: 32767})['turn'] == 1
    assert t.pad_command({5: 32767})['up'] == 1 and t.pad_command({2: 32767})['up'] == -1


def test_lost_pad_is_released(tmp_path):
    path = str(tmp_path / 'js0.sock')
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    pad = t.Pad(path)
    assert pad.poll()
    client, _ = server.accept()
    client.sendall(b'\0' * t.PAD_CONFIG_SIZE + struct.pack('IhBB', 0, -32767, 2, 1))
    assert pad.poll() and t.pad_command(pad.axes)['forward'] == 1
    Path(path).unlink()  # Selkies removes it when the gamepad goes away
    assert not pad.poll() and pad.axes == {}
