# rasPyCNCController - joypad emulator
#
# This file is part of rasPyCNCController.
#
# rasPyCNCController is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# rasPyCNCController is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with rasPyCNCController.  If not, see <http://www.gnu.org/licenses/>.

"""A virtual joypad, created with the Linux uinput system. To rasPyCNC (and to every other program) it looks like a real
USB joypad: it has a /dev/input/event* device and sends evdev events. Button, hat and axis codes are those configured in
pycnc_config.py. No Qt dependency: see joypad_emulator_gui.py for the window."""

import pycnc_config

try:
    import evdev
    from evdev import ecodes
except ImportError:
    evdev = None

DEFAULT_NAME = "rasPyCNC Virtual " + pycnc_config.JOY_IDENTIFIER

AXIS_MIN, AXIS_MAX = 0, 255  # the range of a typical USB joypad

UINPUT_HELP = """The virtual joypad needs write access to /dev/uinput. To enable it:
    sudo modprobe uinput
    echo 'KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"' | \\
        sudo tee /etc/udev/rules.d/70-uinput.rules
    sudo udevadm control --reload && sudo udevadm trigger /dev/uinput"""


class JoypadError(Exception):
    pass


def axisValue(value):
    """-1..1 -> device units"""
    value = max(-1.0, min(1.0, value))
    return round((AXIS_MAX + AXIS_MIN) / 2.0 + value * (AXIS_MAX - AXIS_MIN) / 2.0)


class VirtualJoypad:
    """Controls are numbered from 0, as in pycnc_config. Coordinates follow the evdev convention: -1 is left/up,
    1 is right/down. Changes made while the joypad is unplugged are ignored."""

    def __init__(self, name=DEFAULT_NAME):
        self.name = name
        self._ui = None

    @property
    def connected(self):
        return self._ui is not None

    @property
    def path(self):
        """/dev/input/event*, or None if unplugged (or if this user cannot access the device)"""
        if self._ui is None or self._ui.device is None:
            return None
        return self._ui.device.path

    def plug(self):
        if self._ui is not None:
            return
        if evdev is None:
            raise JoypadError("The python evdev module is not installed")
        center = axisValue(0)
        axes = [(code, evdev.AbsInfo(center, AXIS_MIN, AXIS_MAX, 0, 0, 0))
                for stick in pycnc_config.JOY_AXES for code in stick]
        hats = [(code, evdev.AbsInfo(0, -1, 1, 0, 0, 0)) for hat in pycnc_config.JOY_HATS for code in hat]
        capabilities = {ecodes.EV_KEY: list(pycnc_config.JOY_BUTTONS), ecodes.EV_ABS: axes + hats}
        try:
            self._ui = evdev.UInput(capabilities, name=self.name)
        except (OSError, evdev.UInputError) as e:
            raise JoypadError("Cannot create the virtual joypad: %s\n%s" % (e, UINPUT_HELP)) from e
        # The kernel starts all axes at 0 and drops events that don't change a value: without this, the first
        # "full left" of a stick (0) would be lost
        self._write([(ecodes.EV_ABS, code, center) for code, _ in axes])

    def unplug(self):
        """The device disappears, like when the USB cable is pulled"""
        ui, self._ui = self._ui, None
        if ui is not None:
            ui.close()

    def _write(self, events):
        if self._ui is None:
            return
        for event in events:
            self._ui.write(*event)
        self._ui.syn()

    def button(self, number, pressed):
        if self.connected:
            self._write([(ecodes.EV_KEY, pycnc_config.JOY_BUTTONS[number], int(bool(pressed)))])

    def hat(self, number, x, y):
        if self.connected:
            codeX, codeY = pycnc_config.JOY_HATS[number]
            self._write([(ecodes.EV_ABS, codeX, int(x)), (ecodes.EV_ABS, codeY, int(y))])

    def stick(self, number, x, y):
        if self.connected:
            codeX, codeY = pycnc_config.JOY_AXES[number]
            self._write([(ecodes.EV_ABS, codeX, axisValue(x)), (ecodes.EV_ABS, codeY, axisValue(y))])
