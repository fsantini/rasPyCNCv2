# rasPyCNCController - joypad setup for the Raspberry Pi image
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

"""Finds the joypad connected to this computer and asks the user to press its buttons, one after the other. The result are
the joypad settings of pycnc_config.py. JoypadLearner contains the logic, without GUI and without devices."""

import glob
import threading
import time
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from pyJoy.JoyEvdev import EV_ABS, EV_KEY, InputDeviceReader, evdev, evdev_available

# evdev codes of joypad buttons: BTN_JOYSTICK and BTN_GAMEPAD, BTN_DPAD_*, BTN_TRIGGER_HAPPY*
MAIN_BUTTONS = range(0x120, 0x140)
BUTTON_RANGES = (MAIN_BUTTONS, range(0x220, 0x224), range(0x2c0, 0x2e8))

PRESSED = 0.7  # deflection (0-1) of a stick that counts as "pushed"
CENTERED = 0.3
SETTLE_TIME = 0.2  # s, a released stick must stay in the center for this time
HOLD_TIME = 3.0  # s, then the control is considered stuck, or an analog trigger


@dataclass(frozen=True)
class Step:
    name: str
    group: str  # the steps of a group are skipped together
    part: str  # of the drawing
    title: str
    text: str
    arrow: tuple = None  # direction of a stick or D-pad: (x, y), y downwards
    required: bool = False


STEPS = [
    Step("dpad_right", "dpad", "dpad", "Push the D-pad to the RIGHT", "It moves X/Y slowly, and selects files.", (1, 0)),
    Step("dpad_left", "dpad", "dpad", "Push the D-pad to the LEFT", "", (-1, 0)),
    Step("dpad_up", "dpad", "dpad", "Push the D-pad UP", "", (0, -1)),
    Step("dpad_down", "dpad", "dpad", "Push the D-pad DOWN", "", (0, 1)),
    Step("fast_right", "fast", "stick1", "Push the left stick to the RIGHT, and release it", "It moves X/Y fast.", (1, 0)),
    Step("fast_up", "fast", "stick1", "Push the left stick UP, and release it", "", (0, -1)),
    Step("slow_right", "slow", "stick2", "Push the right stick to the RIGHT, and release it", "It moves X/Y slowly.", (1, 0)),
    Step("slow_up", "slow", "stick2", "Push the right stick UP, and release it", "", (0, -1)),
    Step("z_up", "z", "l1", "Press the button for Z UP", "The tool rises while it is pressed."),
    Step("z_down", "z", "r1", "Press the button for Z DOWN", "The tool goes down while it is pressed."),
    Step("z_up_slow", "zslow", "l2", "Press the button for Z UP, slowly", "For small movements."),
    Step("z_down_slow", "zslow", "r2", "Press the button for Z DOWN, slowly", "For small movements."),
    Step("BTN_ZERO", "BTN_ZERO", "face1", "Press the button for SET ZERO", "Sets the zero of X, Y and Z. In the file list, it "
         "opens a folder.", required=True),
    Step("BTN_ZEROZ", "BTN_ZEROZ", "face2", "Press the button for SET Z ZERO", "Sets only the zero of Z.", required=True),
    Step("BTN_HOME", "BTN_HOME", "face3", "Press the button for GO TO ZERO", "Moves the machine to the zero.", required=True),
    Step("BTN_OK", "BTN_OK", "select", "Press the button for RUN / OK / STOP", "Starts and stops a job, and loads the selected "
         "file.", required=True),
    Step("BTN_CANCEL", "BTN_CANCEL", "start", "Press the button for LOAD / CANCEL / PAUSE", "Opens the file list, and pauses a "
         "job.", required=True),
]
STEP = {step.name: step for step in STEPS}


class JoypadLearner:
    """Goes through STEPS with the events of the joypad (axes from -1 to 1). feed() must be called for each event, and
    tick() regularly. Assignments are ("key", code, 1) or ("axis", code, sign of the value)"""

    def __init__(self, buttons=()):
        self.deviceButtons = set(buttons)  # all the buttons of the joypad, for their numbers
        self.assigned = {}
        self.message = ""
        self._position = 0
        self._history = []
        self._held = None  # the last button accepted, until it is released
        self._ignoreAxes = 0.0  # time
        self._resetGesture()

    @property
    def step(self):
        """None at the end"""
        return STEPS[self._position] if self._position < len(STEPS) else None

    def _resetGesture(self):
        self._value = {}  # of the axes, since the start of this step
        self._changed = {}  # time
        self._peak = {}  # the first value beyond PRESSED, then the largest in the same direction
        self._bothEnds = set()  # axes that were at both ends: triggers go from -1 to 1, and back
        self._key = None  # [code, pressed, time]

    # ------------------------------------------------------------ navigation

    def _next(self, position):
        self._position = position
        if self.step and self.step.name in ("dpad_left", "dpad_down") and self.assigned["dpad_right"][0] == "axis":
            self._position += 1  # an axis has both directions
        self._resetGesture()

    def _accept(self, *assignment):
        self.assigned[self.step.name] = assignment
        self._history.append(self._position)
        self.message = ""
        self._next(self._position + 1)

    def canSkip(self):
        return self.step is not None and not self.step.required

    def skip(self):
        """The joypad doesn't have this control: skip its other directions too"""
        if not self.canSkip():
            return
        members = [n for n, step in enumerate(STEPS) if step.group == self.step.group]
        for n in members:
            self.assigned.pop(STEPS[n].name, None)
        self._history = [n for n in self._history if n not in members] + [members[0]]
        self.message = ""
        self._next(members[-1] + 1)

    def canGoBack(self):
        return bool(self._history)

    def back(self):
        if self._history:
            self._position = self._history.pop()
            self.assigned.pop(self.step.name, None)
            self.message = ""
            self._resetGesture()

    # ------------------------------------------------------------ events

    def feed(self, etype, code, value, now=None):
        now = time.monotonic() if now is None else now
        if self.step is None:
            return
        if etype == EV_KEY:
            if value == 0 and self._held == code:
                self._held = None
                self._ignoreAxes = now + 0.4
            if value == 1 and self.step.arrow is None:
                self._held = code
                self._tryAccept("key", code, 1)
            elif value == 1 and self.step.group == "dpad":
                self._key = [code, True, now]
            elif value == 0 and self._key and self._key[0] == code:
                self._key[1:] = [False, now]
        elif etype == EV_ABS:
            if self.step.arrow is None and (self._held is not None or now < self._ignoreAxes):
                return  # some triggers are both a button and an axis
            if self._value.get(code) != value:
                self._changed[code] = now
            self._value[code] = value
            if abs(value) >= PRESSED:
                peak = self._peak.setdefault(code, value)
                if peak * value < 0:
                    self._bothEnds.add(code)
                elif abs(value) > abs(peak):
                    self._peak[code] = value

    def tick(self, now=None):
        """Recognizes a direction when it is released"""
        now = time.monotonic() if now is None else now
        if self.step is None:
            return
        if self._peak:
            code = max(self._peak, key=lambda c: abs(self._peak[c]))  # the main direction of a stick
            still = now - self._changed[code]
            if abs(self._value[code]) <= CENTERED:
                if still >= SETTLE_TIME:
                    if self.step.arrow is None:
                        self._reject("That is not a button: press another one")
                    else:
                        self._tryAccept("axis", code, 1 if self._peak[code] > 0 else -1)
            elif still >= HOLD_TIME or (code in self._bothEnds and still >= 2 * SETTLE_TIME):
                self._reject("This control doesn't return to the center, like an analog trigger. Release it, and use "
                             "another one")
        elif self._key and not self._key[1] and now - self._key[2] >= SETTLE_TIME:
            self._tryAccept("key", self._key[0], 1)

    def _reject(self, message):
        self.message = message
        self._resetGesture()

    def _tryAccept(self, kind, code, sign):
        for name, (otherKind, otherCode, _) in self.assigned.items():
            if (kind, code) == (otherKind, otherCode):
                self._reject("This is already used: %s" % STEP[name].title)
                return
        if self.step.group == "dpad" and self.assigned.get("dpad_right", (kind,))[0] != kind:
            self._reject("That was not the D-pad: try again")
            return
        self._accept(kind, code, sign)

    # ------------------------------------------------------------ result

    def buttons(self):
        """The codes in the order of their numbers, as other programs count them"""
        return sorted(self.deviceButtons | {code for kind, code, _ in self.assigned.values() if kind == "key"})

    def buttonNumber(self, name):
        """from 0, or None"""
        kind, code, _ = self.assigned.get(name, (None, None, None))
        return self.buttons().index(code) if kind == "key" else None

    def settings(self):
        """The settings of pycnc_config.py, with lists instead of tuples as in JSON"""
        maps = [{"axes": [], "axesMult": [], "hats": [], "hatsMult": [], "btns": [], "btnsMult": []} for _ in "XYZ"]
        hats, axes = [], []

        def add(axis, kind, control, multiplier):
            maps[axis][kind].append(control)
            maps[axis][kind + "Mult"].append(multiplier)

        def addPair(group, kind, pairs, speed):
            controls = [self.assigned[group + "_right"], self.assigned[group + "_up"]]
            for axis, (_, _, sign) in enumerate(controls):
                add(axis, kind, [len(pairs), axis], speed * sign)
            pairs.append([code for _, code, _ in controls])

        for group, speed in (("fast", 50), ("slow", 5)):
            if group + "_right" in self.assigned:
                addPair(group, "axes", axes, speed)
        if "dpad_right" in self.assigned:
            if self.assigned["dpad_right"][0] == "axis":
                addPair("dpad", "hats", hats, 1)
            else:
                for axis, name, direction in ((0, "right", 1), (0, "left", -1), (1, "up", 1), (1, "down", -1)):
                    add(axis, "btns", self.buttonNumber("dpad_" + name), direction)
        for name, speed in (("z_up", 1), ("z_down", -1), ("z_up_slow", 0.1), ("z_down_slow", -0.1)):
            if name in self.assigned:
                add(2, "btns", self.buttonNumber(name), speed)
        result = {name: self.buttonNumber(name) for name in STEP if name.startswith("BTN_")}
        result.update(BTN_SELECT=result["BTN_ZERO"], JOY_BUTTONS=self.buttons(), JOY_HATS=hats, JOY_AXES=axes,
                      JOY_XAXIS_MAP=maps[0], JOY_YAXIS_MAP=maps[1], JOY_ZAXIS_MAP=maps[2])
        return result


# ---------------------------------------------------------------- devices

def findJoypads():
    """[(name, button codes)] of the connected joypads"""
    result = []
    for path in evdev.list_devices() if evdev_available else []:
        try:
            device = evdev.InputDevice(path)
        except OSError:
            continue
        try:
            keys = device.capabilities().get(EV_KEY, [])
            if device.name.strip() and any(code in MAIN_BUTTONS for code in keys):
                result.append((device.name.strip(), [c for c in keys if any(c in r for r in BUTTON_RANGES)]))
        except OSError:
            pass  # just unplugged
        finally:
            device.close()
    return result


def inputDeviceNames():
    """The names of all the input devices, also those that this user can't open"""
    names = set()
    for path in glob.glob("/sys/class/input/event*/device/name"):
        try:
            with open(path, errors="replace") as f:
                names.add(f.read().strip())
        except OSError:
            pass  # just unplugged
    return names


def checkPattern(pattern, name):
    """(usable, message) for the text that rasPyCNC looks for in the names of the devices. See InputDeviceReader"""
    pattern = pattern.strip()
    if not pattern:
        return False, "Enter the name to look for, or a part of it"
    if pattern not in name:
        return False, "This joypad would not be found: the text must be a part of its name, without gaps, and with the same " \
                      "capital letters"
    others = sorted(other for other in inputDeviceNames() - {name} if pattern in other)
    if others and pattern != name:
        return True, "Careful, too generic: other devices of this computer match too (%s)" % ", ".join(others)
    return True, ""


class JoypadFinder(QThread):
    """Looks for joypads until it is stopped. Opening all the devices is too slow for the GUI thread"""

    found = Signal(object)
    INTERVAL = 1.0  # s

    def __init__(self, parent=None):
        QThread.__init__(self, parent)
        self._quit = threading.Event()

    def run(self):
        last = None
        while not self._quit.is_set():
            joypads = findJoypads()
            if joypads != last:
                last = joypads
                self.found.emit(joypads)
            self._quit.wait(self.INTERVAL)

    def stop(self):
        self._quit.set()
        self.wait()


# ---------------------------------------------------------------- GUI

class JoypadDrawing(QWidget):
    """A generic joypad. The control to press is orange, and the ones already set are green, with their number"""

    SIZE = (440.0, 270.0)
    ROUND = {"stick1": (165, 185, 30), "stick2": (275, 185, 30), "face1": (345, 85, 15), "face2": (376, 116, 15),
             "face3": (345, 147, 15), "face4": (314, 116, 15)}  # center and radius
    BARS = {"l2": (60, 6, 70, 18), "l1": (60, 29, 70, 16), "r2": (310, 6, 70, 18), "r1": (310, 29, 70, 16),
            "select": (172, 100, 34, 16), "start": (234, 100, 34, 16)}  # x, y, width, height
    DPAD = (95, 116, 34)

    IDLE, CURRENT, BLINK, DONE = QColor("#5b626b"), QColor("#ff8f00"), QColor("#ffd180"), QColor("#2e7d32")

    def __init__(self, parent=None):
        QWidget.__init__(self, parent)
        self.setMinimumSize(440, 270)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.current = None
        self.arrow = None
        self.labels = {}  # part -> text
        self.blink = False

    def show_(self, current, arrow, labels):
        self.current, self.arrow, self.labels = current, arrow, labels
        self.update()

    def toggleBlink(self):
        self.blink = not self.blink
        self.update()

    def color(self, part):
        if part == self.current:
            return self.BLINK if self.blink else self.CURRENT
        return self.DONE if part in self.labels else self.IDLE

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = min(self.width() / self.SIZE[0], self.height() / self.SIZE[1])
        p.translate((self.width() - self.SIZE[0] * scale) / 2, (self.height() - self.SIZE[1] * scale) / 2)
        p.scale(scale, scale)
        font = p.font()
        font.setPixelSize(13)
        font.setBold(True)
        p.setFont(font)

        for part in ("l2", "l1", "r2", "r1"):  # behind the body
            self.drawBar(p, part)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#c3c9d0"))
        for x, angle in ((75, 14), (365, -14)):  # the grips
            p.save()
            p.translate(x, 170)
            p.rotate(angle)
            p.drawRoundedRect(QRectF(-42, -85, 84, 170), 42, 42)
            p.restore()
        p.drawRoundedRect(QRectF(40, 48, 360, 145), 60, 60)

        for part in ("select", "start"):
            self.drawBar(p, part)
        for part, (x, y, r) in self.ROUND.items():
            self.drawControl(p, part, lambda: p.drawEllipse(QPointF(x, y), r, r), QRectF(x - r, y - r, 2 * r, 2 * r))
        x, y, r = self.DPAD
        arm = r / 3.0
        cross = QPolygonF([QPointF(x + a * arm, y + b * arm) for a, b in (
            (-1, -3), (1, -3), (1, -1), (3, -1), (3, 1), (1, 1), (1, 3), (-1, 3), (-1, 1), (-3, 1), (-3, -1), (-1, -1))])
        self.drawControl(p, "dpad", lambda: p.drawPolygon(cross), QRectF(x - r, y - r, 2 * r, 2 * r))
        if self.arrow and self.current:
            x, y, r = self.DPAD if self.current == "dpad" else self.ROUND[self.current]
            self.drawArrow(p, x, y, r)

    def drawBar(self, p, part):
        rect = QRectF(*self.BARS[part])
        self.drawControl(p, part, lambda: p.drawRoundedRect(rect, 7, 7), rect)

    def drawControl(self, p, part, draw, rect):
        p.setPen(QPen(QColor("#30353b"), 1.5))
        p.setBrush(self.color(part))
        draw()
        if part in self.labels and part != self.current:
            p.setPen(QColor("white"))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.labels[part])

    def drawArrow(self, p, x, y, r):
        dx, dy = self.arrow

        def point(along, across):  # distance from the center in the direction of the arrow, and to its side
            return QPointF(x + dx * along - dy * across, y + dy * along + dx * across)
        p.setPen(QPen(QColor("white"), 1.5))
        p.setBrush(QColor("#d32f2f"))
        p.drawPolygon(QPolygonF([point(2, -5), point(r, -5), point(r, -13), point(r + 18, 0), point(r, 13), point(r, 5),
                                 point(2, 5)]))


class JoypadDialog(QDialog):
    """After exec(), result_ contains the settings"""

    def __init__(self, parent=None):
        QDialog.__init__(self, parent)
        self.setWindowTitle("Set up the joypad")
        self.result_ = None
        self.learner = None
        self.reader = None
        self.joypads = {}  # name -> button codes
        self.connected = False

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.device = QComboBox()
        self.device.currentTextChanged.connect(self.selectDevice)
        form.addRow("Joypad", self.device)
        self.pattern = QLineEdit()
        self.pattern.setToolTip("rasPyCNC uses the joypad whose name contains this text. Remove a part of the name, e.g. the "
                                "manufacturer, to use similar joypads too")
        self.pattern.textChanged.connect(self.patternChanged)
        form.addRow("Name to look for", self.pattern)
        self.patternMessage = QLabel()
        self.patternMessage.setWordWrap(True)
        self.patternMessage.setStyleSheet("color: #c0392b")
        form.addRow("", self.patternMessage)
        self.patternValid = False
        layout.addLayout(form)
        self.title = QLabel()
        font = self.title.font()
        font.setPointSizeF(font.pointSizeF() * 1.4)
        font.setBold(True)
        self.title.setFont(font)
        self.text = QLabel()
        for label in (self.title, self.text):
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title)
        layout.addWidget(self.text)
        self.drawing = JoypadDrawing()
        layout.addWidget(self.drawing, 1)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setMinimumHeight(self.message.fontMetrics().height() * 2)
        self.message.setStyleSheet("color: #c0392b")
        layout.addWidget(self.message)
        self.progress = QProgressBar()
        self.progress.setRange(0, len(STEPS))
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.okButton = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.okButton.setText("Use this joypad")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.backButton = QPushButton("Back")
        self.backButton.clicked.connect(self.back)
        self.skipButton = QPushButton("My joypad doesn't have it")
        self.skipButton.clicked.connect(self.skip)
        row = QHBoxLayout()
        row.addWidget(self.backButton)
        row.addWidget(self.skipButton)
        row.addWidget(buttons, 1)
        layout.addLayout(row)
        self.resize(560, 620)

        self.tickTimer = QTimer(self)
        self.tickTimer.timeout.connect(self.tick)
        self.tickTimer.start(50)
        self.blinkTimer = QTimer(self)
        self.blinkTimer.timeout.connect(self.drawing.toggleBlink)
        self.blinkTimer.start(450)
        self.finder = JoypadFinder(self)
        self.finder.found.connect(self.setJoypads)
        self.patternChanged()
        self.finder.start()

    # ------------------------------------------------------------ devices

    def setJoypads(self, joypads):
        """The current joypad stays in the list if it is unplugged: it can be connected again"""
        current = self.device.currentText()
        for name, buttons in joypads:
            self.joypads[name] = buttons
        names = [name for name, _ in joypads]
        if current and current not in names and self.learner.canGoBack():
            names.insert(0, current)
        self.device.blockSignals(True)
        self.device.clear()
        self.device.addItems(list(dict.fromkeys(names)))
        self.device.setCurrentIndex(max(0, self.device.findText(current)) if names else -1)
        self.device.blockSignals(False)
        if self.device.currentText() != current:
            self.selectDevice(self.device.currentText())

    def selectDevice(self, name):
        self.stopReader()
        self.learner = None
        self.pattern.setText(name)
        self.patternChanged()
        if name:
            self.learner = JoypadLearner(self.joypads[name])
            self.reader = InputDeviceReader(name, parent=self)  # grabs it: the desktop doesn't receive the buttons
            self.reader.input_event.connect(self.inputEvent)
            self.reader.connection_changed.connect(self.connectionChanged)
            self.reader.start()
        self.refresh()

    def patternChanged(self):
        name = self.device.currentText()
        self.pattern.setEnabled(bool(name))
        self.patternValid, message = checkPattern(self.pattern.text(), name) if name else (False, "")
        self.patternMessage.setText(message)
        self.patternMessage.setVisible(bool(message))
        self.refresh()

    def stopReader(self):
        reader, self.reader = self.reader, None
        self.connected = False
        if reader is not None:
            reader.input_event.disconnect(self.inputEvent)
            reader.connection_changed.disconnect(self.connectionChanged)
            reader.stop()

    def connectionChanged(self, connected):
        self.connected = connected
        self.refresh()

    # ------------------------------------------------------------ steps

    def inputEvent(self, etype, code, value):
        if self.learner is not None:
            self.learner.feed(etype, code, value)
            self.refresh()

    def tick(self):
        if self.learner is not None:
            before = self.learner.step, self.learner.message
            self.learner.tick()
            if before != (self.learner.step, self.learner.message):
                self.refresh()

    def back(self):
        self.learner.back()
        self.refresh()

    def skip(self):
        self.learner.skip()
        self.refresh()

    def refresh(self):
        learner = self.learner
        step = learner.step if learner else None
        finished = learner is not None and step is None
        self.okButton.setEnabled(finished and self.patternValid)
        self.backButton.setEnabled(learner is not None and learner.canGoBack())
        self.skipButton.setEnabled(learner is not None and learner.canSkip())
        self.message.setText(learner.message if learner else "")
        self.progress.setValue(STEPS.index(step) if step else len(STEPS) if finished else 0)
        if learner is None:
            self.title.setText("Connect the joypad to this computer")
            self.text.setText("It is found automatically." if evdev_available else
                              "The python evdev module is needed: pip install evdev")
            self.message.setText("If it isn't found, your user may not be allowed to read it: "
                                 "sudo usermod -aG input $USER, then log in again." if evdev_available else "")
        elif finished:
            self.title.setText("Done")
            self.text.setText("The numbers are those shown by rasPyCNC, e.g. Run (%d)."
                              % (learner.buttonNumber("BTN_OK") + 1))
        else:
            self.title.setText(step.title)
            hint = "" if step.arrow else " The orange button is only a suggestion: press the one you prefer."
            self.text.setText((step.text + hint).strip())
            if not self.connected:
                self.message.setText("Waiting for the joypad. Is it connected, and not used by another program?")
        self.drawing.show_(step.part if step else None, step.arrow if step else None, self.labels())

    def labels(self):
        if self.learner is None:
            return {}
        result = {}
        for name in self.learner.assigned:
            number = self.learner.buttonNumber(name)
            step = STEP[name]
            result[step.part] = "\u2713" if step.arrow or number is None else str(number + 1)
        return result

    def accept(self):
        if self.learner is not None and self.learner.step is None and self.patternValid:
            self.result_ = dict(self.learner.settings(), JOY_IDENTIFIER=self.pattern.text().strip())
            QDialog.accept(self)

    def done(self, result):
        self.tickTimer.stop()
        self.blinkTimer.stop()
        self.finder.stop()
        self.stopReader()
        QDialog.done(self, result)
