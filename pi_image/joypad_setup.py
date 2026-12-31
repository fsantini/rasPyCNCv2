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

"""The window that finds the joypad connected to this computer and asks the user to press its buttons, one after the other.
The logic is in joypad_learner.py"""

import threading

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from pi_image.joypad_learner import STEP, STEPS, JoypadLearner, checkPattern, findJoypads
from pyJoy.JoyEvdev import InputDeviceReader, evdev_available

# ---------------------------------------------------------------- devices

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
