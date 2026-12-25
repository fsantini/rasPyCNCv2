"""The virtual joypad (uinput), read by the real InputDeviceReader. Skipped where uinput is not available. The real input
devices of the machine stay hidden: the reader only sees the virtual one."""
import os
import uuid

import pytest
from PySide6.QtWidgets import QMessageBox

import pycnc_config
from conftest import make_writer, wait_until
from emulator.joypad_emulator import JoypadError, VirtualJoypad, axisValue
from pyJoy.JoyEvdev import EV_ABS, EV_KEY, InputDeviceReader, InputHub

evdev = pytest.importorskip("evdev")

BTN = pycnc_config.JOY_BUTTONS
HAT_X, HAT_Y = pycnc_config.JOY_HATS[0]
STICK_X, STICK_Y = pycnc_config.JOY_AXES[0]


def device_name(path):
    """The name of an input device, without opening it"""
    try:
        with open("/sys/class/input/%s/device/name" % os.path.basename(path)) as f:
            return f.read().strip()
    except OSError:
        return None


@pytest.fixture
def pad(monkeypatch):
    joypad = VirtualJoypad("rasPyCNC test %s" % uuid.uuid4().hex[:12])
    list_devices = evdev.list_devices
    monkeypatch.setattr(evdev, "list_devices",
                        lambda *a: [p for p in list_devices(*a) if device_name(p) == joypad.name])
    monkeypatch.setattr(InputDeviceReader, "RESCAN_INTERVAL", 0.1)
    try:
        joypad.plug()
    except JoypadError as e:
        pytest.skip(str(e).splitlines()[0])
    if not wait_until(evdev.list_devices, timeout=3):  # udev needs a moment to set the permissions
        joypad.unplug()
        pytest.skip("no permission to read the virtual joypad")
    yield joypad
    joypad.unplug()


class Consumer:
    def __init__(self):
        self.events = []
        self.resets = 0

    def handleInputEvent(self, etype, code, value):
        self.events.append((etype, code, value))

    def resetInputState(self):
        self.resets += 1


@pytest.fixture
def hub(qtbot, pad):
    h = InputHub(pad.name)  # with a reader, in spite of InputHub.disableReaders
    InputHub._hubs[pad.name] = h
    assert wait_until(lambda: h.connected, qtbot=qtbot)
    yield h
    h.reader.stop()


@pytest.fixture
def consumer(hub):
    c = Consumer()
    hub.activate(c)
    return c


def test_axis_value():
    assert [axisValue(v) for v in (-2, -1, 0, 1, 2)] == [0, 0, 128, 255, 255]


def test_events(qtbot, pad, consumer):
    pad.stick(0, -1, 0)  # full left as the very first event: must not be lost
    pad.stick(0, 0, 0.5)
    pad.hat(0, 1, -1)
    pad.button(0, True)
    pad.button(0, False)
    assert wait_until(lambda: (EV_KEY, BTN[0], 0) in consumer.events, qtbot=qtbot)
    moves = [e for e in consumer.events if e[0] in (EV_ABS, EV_KEY)]
    left = moves.index((EV_ABS, STICK_X, -1.0))
    assert moves[left:] == [(EV_ABS, STICK_X, -1.0), (EV_ABS, STICK_X, 0.0),
                            (EV_ABS, STICK_Y, pytest.approx(0.5, abs=0.01)),
                            (EV_ABS, HAT_X, 1.0), (EV_ABS, HAT_Y, -1.0), (EV_KEY, BTN[0], 1.0), (EV_KEY, BTN[0], 0.0)]


def test_device_is_grabbed(pad, hub):
    device = evdev.InputDevice(evdev.list_devices()[0])
    with pytest.raises(OSError):
        device.grab()
    device.close()


def test_unplug_and_reconnect(qtbot, pad, hub, consumer):
    pad.hat(0, 1, 0)
    assert wait_until(lambda: (EV_ABS, HAT_X, 1.0) in consumer.events, qtbot=qtbot)
    pad.unplug()
    assert wait_until(lambda: not hub.connected, qtbot=qtbot)
    assert consumer.resets == 1  # the held hat is forgotten
    pad.button(0, True)  # ignored
    pad.plug()
    assert wait_until(lambda: hub.connected, qtbot=qtbot)
    pad.button(1, True)
    assert wait_until(lambda: (EV_KEY, BTN[1], 1.0) in consumer.events, qtbot=qtbot)
    assert (EV_KEY, BTN[0], 1.0) not in consumer.events


def test_window_controls(qtbot, pad, consumer):
    from PySide6.QtCore import QPoint, Qt
    from emulator.joypad_emulator_gui import JoypadWindow
    window = JoypadWindow(pad)
    qtbot.addWidget(window)
    window.show()
    left = Qt.MouseButton.LeftButton
    hatWidget = window.hats[0]
    qtbot.mousePress(hatWidget, left, pos=QPoint(hatWidget.width() - 20, hatWidget.height() // 2))
    qtbot.mouseRelease(hatWidget, left)
    qtbot.mouseClick(window.buttons[8], left)
    assert wait_until(lambda: (EV_KEY, BTN[8], 0.0) in consumer.events, qtbot=qtbot)
    hats = [e for e in consumer.events if e[1] in (HAT_X, HAT_Y) and e[0] == EV_ABS]
    assert hats == [(EV_ABS, HAT_X, 1.0), (EV_ABS, HAT_X, 0.0)]
    qtbot.mouseClick(window.plugButton, left)
    assert not pad.connected and not window.controls.isEnabled()
    qtbot.mouseClick(window.plugButton, left)
    assert pad.connected and window.controls.isEnabled()


def test_jog_and_unplug_in_the_program(qtbot, pad, hub, emulator11, monkeypatch):
    """Virtual joypad -> kernel -> reader thread -> jog screen -> Grbl. The machine stops if the joypad is unplugged."""
    from raspyCNC import MainWindow
    for name in ('question', 'information', 'warning', 'critical'):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(pycnc_config, "JOY_IDENTIFIER", pad.name)
    window = MainWindow(make_writer(emulator11))
    qtbot.addWidget(window)
    window.start_app()
    assert wait_until(lambda: window.currentWidget() is window.jogWidget, qtbot=qtbot)
    pad.stick(0, 1, 0)
    assert wait_until(lambda: emulator11.snapshot()['mpos'][0] > 1, qtbot=qtbot)
    pad.unplug()
    assert wait_until(lambda: not hub.connected, qtbot=qtbot)
    assert wait_until(lambda: emulator11.snapshot()['state'] == 'Idle' and not window.worker.is_busy(), qtbot=qtbot)
    stopped = emulator11.snapshot()['mpos']
    qtbot.wait(300)
    assert emulator11.snapshot()['mpos'] == stopped
    window.close()
