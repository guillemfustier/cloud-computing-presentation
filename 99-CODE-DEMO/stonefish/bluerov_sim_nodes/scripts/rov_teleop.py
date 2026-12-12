#!/usr/bin/env python3
"""Drives the BlueROV2 with a gamepad or the keyboard: small window that publishes thruster setpoints.

The gamepad is the one plugged into the user's computer: the browser reads it and Selkies offers it
here on a UNIX socket (always laid out as an Xbox pad). The keyboard works while this window has
the focus. It only publishes while something is pressed, plus a few zeros when released, so it
does not fight with whoever controls the ROV over ROS.
"""
import os
import socket
import struct
import time

PAD_SOCKET = '/tmp/selkies_js0.sock'
PAD_CONFIG_SIZE = struct.calcsize('255sHH512H64B')  # sent once by Selkies when we connect
PAD_EVENT = struct.Struct('IhBB')  # time, value, type, number (struct js_event of Linux)
EVENT_AXIS = 0x02
AXIS_LX, AXIS_LY, AXIS_L2, AXIS_RX, AXIS_R2 = 0, 1, 2, 3, 5
DEADZONE = 0.12
PERIOD_MS = 50
ZEROS_ON_RELEASE = 10
KEY_RELEASE_MS = 60  # X11 autorepeat sends release + press: wait to see if it is a real release

# key: (movement, sign). Movements: forward, right, turn (right), up
KEYS = {
    'up': ('forward', 1), 'down': ('forward', -1), 'left': ('turn', -1), 'right': ('turn', 1),
    'd': ('right', 1), 'a': ('right', -1), 'w': ('up', 1), 's': ('up', -1),
}
IDLE = {'forward': 0.0, 'right': 0.0, 'turn': 0.0, 'up': 0.0}


def mix(command, gain):
    """Setpoints of the 8 thrusters. T1-T4 are scaled together so that none goes over the gain."""
    f, r, t, u = (command[k] for k in ('forward', 'right', 'turn', 'up'))
    horizontal = [f - r - t, f + r + t, -f - r + t, -f + r - t]
    top = max(1.0, *(abs(v) for v in horizontal))
    return [gain * v / top for v in horizontal] + [gain * u] * 4


def stick(value):
    v = max(-1.0, min(1.0, value / 32767))
    return 0.0 if abs(v) < DEADZONE else (v - DEADZONE * (1 if v > 0 else -1)) / (1 - DEADZONE)


def trigger(value):
    # Released is -32767, but Selkies sends 0 (half pressed) when it connects
    v = 0.0 if value == 0 else (value + 32767) / 65534
    return 0.0 if v < DEADZONE else v


def pad_command(axes):
    return {
        'forward': -stick(axes.get(AXIS_LY, 0)),
        'right': stick(axes.get(AXIS_LX, 0)),
        'turn': stick(axes.get(AXIS_RX, 0)),
        'up': trigger(axes.get(AXIS_R2, 0)) - trigger(axes.get(AXIS_L2, 0)),
    }


def key_command(pressed):
    command = dict(IDLE)
    for key in pressed:
        movement, sign = KEYS[key]
        command[movement] += sign
    return command


def add(a, b):
    return {k: max(-1.0, min(1.0, a[k] + b[k])) for k in a}


class Pad:
    """Reads the gamepad without blocking. A lost gamepad counts as released."""

    def __init__(self, path=PAD_SOCKET):
        self.path, self.sock, self.inode = path, None, None
        self._reset()

    def _reset(self):
        if self.sock:
            self.sock.close()
        self.sock, self.axes, self.data, self.configured = None, {}, b'', False

    def _inode(self):
        try:
            return os.stat(self.path).st_ino
        except OSError:
            return None

    def poll(self):
        """Returns whether there is a gamepad; its state is left in self.axes."""
        inode = self._inode()
        if self.sock and inode != self.inode:  # unplugged, or the page was reloaded
            self._reset()
        if not self.sock:
            if inode is None:
                return False
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.setblocking(False)
            try:
                sock.connect(self.path)
            except OSError:
                sock.close()
                return False
            self.sock, self.inode = sock, inode
        try:
            while True:
                chunk = self.sock.recv(4096)
                if not chunk:
                    self._reset()
                    return False
                self.data += chunk
        except BlockingIOError:
            pass
        except OSError:
            self._reset()
            return False
        if not self.configured:
            if len(self.data) < PAD_CONFIG_SIZE:
                return True
            self.data, self.configured = self.data[PAD_CONFIG_SIZE:], True
        while len(self.data) >= PAD_EVENT.size:
            _, value, kind, number = PAD_EVENT.unpack(self.data[:PAD_EVENT.size])
            self.data = self.data[PAD_EVENT.size:]
            if kind & EVENT_AXIS:
                self.axes[number] = value
        return True


def main():
    import tkinter as tk

    import rclpy
    from std_msgs.msg import Float64MultiArray

    rclpy.init()
    node = rclpy.create_node('rov_teleop')
    topic = node.declare_parameter('thruster_topic', '/bluerov/controller/thruster_setpoints_sim').value
    gain = node.declare_parameter('gain', 0.6).value
    publisher = node.create_publisher(Float64MultiArray, topic, 10)

    root = tk.Tk()
    root.title('ROV control')
    root.geometry('-0+0')
    root.resizable(False, False)
    status = tk.StringVar()
    tk.Label(root, textvariable=status, font=('monospace', 10), justify='left', padx=10, pady=6).pack(anchor='w')
    tk.Label(root, justify='left', padx=10, pady=6, font=('monospace', 9), text=(
        'Gamepad: left stick move, right stick turn, R2 up, L2 down\n'
        'Keyboard (click here first): arrows move/turn, A D sideways, W S up/down')).pack(anchor='w')

    pad, pressed, releases = Pad(), set(), {}

    def on_press(event):
        key = event.keysym.lower()
        if key in KEYS:
            if key in releases:
                root.after_cancel(releases.pop(key))
            pressed.add(key)

    def on_release(event):
        key = event.keysym.lower()
        if key in pressed:
            if key in releases:
                root.after_cancel(releases.pop(key))
            releases[key] = root.after(KEY_RELEASE_MS, lambda: (pressed.discard(key), releases.pop(key, None)))

    root.bind('<KeyPress>', on_press)
    root.bind('<KeyRelease>', on_release)
    root.bind('<FocusOut>', lambda _: pressed.clear())

    zeros = 0

    def tick():
        nonlocal zeros
        if not rclpy.ok():
            root.destroy()
            return
        connected = pad.poll()
        command = add(pad_command(pad.axes) if connected else IDLE, key_command(pressed))
        if any(command.values()):
            zeros = ZEROS_ON_RELEASE
            publisher.publish(Float64MultiArray(data=mix(command, gain)))
        elif zeros:
            zeros -= 1
            publisher.publish(Float64MultiArray(data=[0.0] * 8))
        status.set('Gamepad: ' + ('connected' if connected else 'none (plug it in and press a button)') + '\n'
                   + '  '.join(f'{k} {v:+.1f}' for k, v in command.items()))
        root.after(PERIOD_MS, tick)

    tick()
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        if rclpy.ok():
            publisher.publish(Float64MultiArray(data=[0.0] * 8))
            time.sleep(0.1)  # let it leave before closing
            rclpy.shutdown()


if __name__ == '__main__':
    main()
