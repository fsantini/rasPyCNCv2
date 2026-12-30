# rasPyCNCController
# Copyright 2016 Francesco Santini <francesco.santini@gmail.com>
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

# Input device handling (joypad, ShuttleXpress) through the Linux evdev system.
#
# Design of the Python 3 port:
#   In the original version every screen (jog, file list, run) opened its own handle to the joypad and grabbed it
#   (EVIOCGRAB) when it was activated. A grab fails if another handle still holds it, and the screens were
#   switched before the previous one released its grab: e.g. at the end of a job the jog screen was started
#   before the run screen was stopped, so the joypad did not work in the jog screen.
#
#   Now there is one InputHub per physical device. It owns a single reader thread that opens and grabs the device
#   once (and reopens it if it is unplugged). The events are forwarded to the GUI thread and dispatched to the
#   one consumer that is currently active. Screens simply activate/deactivate their consumer, in any order.

import select
import threading

from PySide6.QtCore import QObject, QThread, Signal

import pycnc_config

try:
    import evdev
    evdev_available = True
except ImportError:
    evdev = None
    evdev_available = False

# evdev constants (defined here so that the module works without evdev, e.g. in tests)
EV_SYN = 0
EV_KEY = 1
EV_REL = 2
EV_ABS = 3
SYN_REPORT = 0


def findAxisTuple(code, codeDoubleList):
    # E.g. The JOY_HATS are [ [100,101], [102,103] ]. Code is 102. This function will return (1,0)
    for axisN, axis in enumerate(codeDoubleList):
        if code in axis:
            return (axisN, axis.index(code))
    return None


def findHatAxisTuple(code):
    return findAxisTuple(code, pycnc_config.JOY_HATS)


def findAxesAxisTuple(code):
    return findAxisTuple(code, pycnc_config.JOY_AXES)


def isButton(code):
    return code in pycnc_config.JOY_BUTTONS


class InputDeviceReader(QThread):
    """Reads the events of the first input device whose name contains `identifier`. Absolute axes are normalized
    to -1..1 (hats, which have a range of -1..1, are passed through). The device is grabbed for exclusive use."""

    input_event = Signal(int, int, float)  # type, code, value
    connection_changed = Signal(bool)

    RESCAN_INTERVAL = 2.0  # s

    def __init__(self, identifier, grab=True, parent=None):
        QThread.__init__(self, parent)
        self.identifier = identifier
        self.grab = grab
        self.device = None
        self._quit = threading.Event()
        self._absinfo = {}

    def _findDevice(self):
        """The device with exactly this name, otherwise the first one that contains it. Some joypads have more devices:
        "Wireless Controller", "Wireless Controller Touchpad"..."""
        found = None
        for path in evdev.list_devices():
            try:
                dev = evdev.InputDevice(path)
            except OSError:
                continue
            if dev.name.strip() == self.identifier.strip():
                if found is not None:
                    found.close()
                return dev
            if found is None and self.identifier in dev.name:
                found = dev
            else:
                dev.close()
        return found

    def _openDevice(self):
        dev = self._findDevice()
        if dev is None:
            return False
        try:
            if self.grab:
                dev.grab()
            self._absinfo = {}
            caps = dev.capabilities(absinfo=True)
            for code, info in caps.get(EV_ABS, []):
                self._absinfo[code] = (info.min, info.max)
        except OSError as e:
            print("Cannot use input device %s: %s" % (dev.name, e))
            dev.close()
            return False
        self.device = dev
        print("Input device connected:", dev.name, dev.path)
        self.connection_changed.emit(True)
        return True

    def _closeDevice(self):
        dev = self.device
        self.device = None
        if dev is None:
            return
        try:
            if self.grab:
                dev.ungrab()
        except OSError:
            pass
        try:
            dev.close()
        except OSError:
            pass
        self.connection_changed.emit(False)

    def normalize(self, code, value):
        info = self._absinfo.get(code)
        if info is None:
            return float(value)
        vmin, vmax = info
        if vmax - vmin <= 2:  # hat: -1, 0, 1
            return float(value)
        center = (vmax + vmin) / 2.0
        half = (vmax - vmin) / 2.0
        v = (value - center) / half
        if abs(v) < pycnc_config.JOY_AXIS_DEADZONE:
            return 0.0
        return max(-1.0, min(1.0, v))

    def run(self):
        if not evdev_available:
            print("Evdev system not available!")
            return
        while not self._quit.is_set():
            if self.device is None:
                if not self._openDevice():
                    self._quit.wait(self.RESCAN_INTERVAL)
                    continue
            try:
                r, _, _ = select.select([self.device.fd], [], [], 0.2)
                if not r:
                    continue
                for event in self.device.read():
                    value = event.value
                    if event.type == EV_ABS:
                        value = self.normalize(event.code, value)
                    self.input_event.emit(event.type, event.code, float(value))
            except (OSError, ValueError):
                print("Input device disconnected:", self.identifier)
                self._closeDevice()
        self._closeDevice()

    def stop(self):
        self._quit.set()
        self.wait(2000)


class InputHub(QObject):
    """Dispatches the events of one input device to the active consumer. Lives in the GUI thread."""

    _hubs = {}

    def __init__(self, identifier, startReader=True):
        QObject.__init__(self)
        self.identifier = identifier
        self.activeConsumer = None
        self.connected = False
        self.reader = None
        if startReader and evdev_available:
            self.reader = InputDeviceReader(identifier)
            self.reader.input_event.connect(self.dispatchEvent)  # queued into the GUI thread
            self.reader.connection_changed.connect(self._connectionChanged)
            self.reader.start()

    @classmethod
    def get(cls, identifier):
        hub = cls._hubs.get(identifier)
        if hub is None:
            hub = InputHub(identifier, startReader=not getattr(cls, 'disableReaders', False))
            cls._hubs[identifier] = hub
        return hub

    @classmethod
    def shutdownAll(cls):
        for hub in cls._hubs.values():
            if hub.reader is not None:
                hub.reader.stop()
        cls._hubs = {}

    def _connectionChanged(self, connected):
        self.connected = connected
        if not connected and self.activeConsumer is not None:
            self.activeConsumer.resetInputState()

    def activate(self, consumer):
        if self.activeConsumer is consumer:
            return
        if self.activeConsumer is not None:
            self.activeConsumer.resetInputState()
        self.activeConsumer = consumer

    def release(self, consumer):
        if self.activeConsumer is consumer:
            consumer.resetInputState()
            self.activeConsumer = None

    def dispatchEvent(self, etype, code, value):
        if self.activeConsumer is not None:
            self.activeConsumer.handleInputEvent(etype, int(code), value)

    # for tests and simulations
    def injectEvent(self, etype, code, value):
        self.dispatchEvent(etype, code, value)


class JoyEvdev:
    """Mixin for joypad event consumers. Redefine processButton, processHat, processAxes and processSYN.
    start() activates the consumer (it receives the events), stop() deactivates it."""

    # values
    BUTTON_DOWN = 1
    BUTTON_UP = 0

    identifier = None  # defaults to pycnc_config.JOY_IDENTIFIER

    def initJoy(self):
        self.hub = InputHub.get(self.identifier or pycnc_config.JOY_IDENTIFIER)

    # redefine these stubs to do something useful in subclasses
    def processButton(self, code, value):
        pass

    def processHat(self, hatCode, value):
        pass

    def processAxes(self, axesCode, value):
        pass

    # this is called at the end of the event block, in case we want to process multiple events together (e.g. diagonal moves)
    def processSYN(self):
        pass

    # called when the consumer is activated/deactivated: forget pressed buttons etc.
    def resetInputState(self):
        pass

    def handleInputEvent(self, etype, code, value):
        if etype == EV_SYN:
            if code == SYN_REPORT:
                self.processSYN()
            return

        if etype == EV_KEY and isButton(code):
            self.processButton(code, int(value))
            return

        if etype == EV_ABS:
            hatCode = findHatAxisTuple(code)
            if hatCode is not None:
                self.processHat(hatCode, int(value))
                return

            axesCode = findAxesAxisTuple(code)
            if axesCode is not None:
                self.processAxes(axesCode, value)

    def start(self):
        self.hub.activate(self)

    def stop(self):
        self.hub.release(self)

    def isActive(self):
        return self.hub.activeConsumer is self


class JoyEvdevUIEventGenerator(QObject, JoyEvdev):
    """Generates user interface events (navigation, ok, cancel) from the joypad"""

    event_right = Signal()
    event_left = Signal()
    event_up = Signal()
    event_down = Signal()

    event_select = Signal()
    event_ok = Signal()
    event_cancel = Signal()

    def __init__(self, parent=None):
        QObject.__init__(self, parent)
        self.initJoy()

        self.BUTTON_OK = pycnc_config.JOY_BUTTONS[pycnc_config.BTN_OK]
        self.BUTTON_SELECT = pycnc_config.JOY_BUTTONS[pycnc_config.BTN_SELECT]
        self.BUTTON_CANCEL = pycnc_config.JOY_BUTTONS[pycnc_config.BTN_CANCEL]

    def processButton(self, btnCode, value):
        if value != self.BUTTON_DOWN:
            return
        if btnCode == self.BUTTON_OK:
            self.event_ok.emit()
        elif btnCode == self.BUTTON_CANCEL:
            self.event_cancel.emit()
        elif btnCode == self.BUTTON_SELECT:
            self.event_select.emit()
        else:
            self.processDirectionButton(pycnc_config.JOY_BUTTONS.index(btnCode))

    def processDirectionButton(self, number):
        """The D-pad of some joypads consists of buttons, mapped to the X and Y movements"""
        for config, positive, negative in ((pycnc_config.JOY_XAXIS_MAP, self.event_right, self.event_left),
                                           (pycnc_config.JOY_YAXIS_MAP, self.event_up, self.event_down)):
            if number in config['btns']:
                (positive if config['btnsMult'][config['btns'].index(number)] > 0 else negative).emit()

    def processHat(self, hatCode, value):
        if hatCode in pycnc_config.JOY_XAXIS_MAP['hats']:
            # this is a X hat movement
            direction = value * pycnc_config.JOY_XAXIS_MAP['hatsMult'][
                pycnc_config.JOY_XAXIS_MAP['hats'].index(hatCode)]
            if direction > 0:
                self.event_right.emit()
            elif direction < 0:
                self.event_left.emit()
        elif hatCode in pycnc_config.JOY_YAXIS_MAP['hats']:
            # this is a Y hat movement. The direction that moves the machine towards +Y is "up"
            # (the original code had this inverted: evdev reports -1 when the hat is pressed up)
            direction = value * pycnc_config.JOY_YAXIS_MAP['hatsMult'][
                pycnc_config.JOY_YAXIS_MAP['hats'].index(hatCode)]
            if direction > 0:
                self.event_up.emit()
            elif direction < 0:
                self.event_down.emit()
