#!/usr/bin/env python3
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

"""
Graphical joypad emulator. It creates a virtual joypad that rasPyCNC finds like a real one, and shows its controls in a
window: click the buttons, drag the sticks and the hat.

    python3 emulator/joypad_emulator_gui.py
    python3 raspyCNC.py -d

run_simulation.py starts it together with the Grbl emulator and rasPyCNC.
"""

import argparse
import math
import os
import signal
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QPointF, Qt, Signal  # noqa: E402
from PySide6.QtGui import QColor, QPainter, QPen  # noqa: E402
from PySide6.QtWidgets import (QApplication, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,  # noqa: E402
                               QWidget)  # noqa: E402

import pycnc_config  # noqa: E402
from emulator.joypad_emulator import DEFAULT_NAME, JoypadError, VirtualJoypad  # noqa: E402
from emulator.window_place import addPlaceArgument, placeWindow  # noqa: E402


class PadWidget(QWidget):
    """A stick (analog) or a hat (digital, 8 directions). It springs back to the center when released."""

    moved = Signal(float, float)

    def __init__(self, digital=False, parent=None):
        QWidget.__init__(self, parent)
        self.digital = digital
        self.pos_ = (0.0, 0.0)
        self.setFixedSize(130, 130)

    def _radius(self):
        return min(self.width(), self.height()) / 2.0 - 18

    def _set(self, x, y):
        if (x, y) != self.pos_:
            self.pos_ = (x, y)
            self.moved.emit(x, y)
            self.update()

    def _follow(self, point):
        x = (point.x() - self.width() / 2.0) / self._radius()
        y = (point.y() - self.height() / 2.0) / self._radius()
        length = math.hypot(x, y)
        if self.digital:
            if length < 0.3:
                x = y = 0.0
            else:  # nearest of the 8 directions
                angle = round(math.atan2(y, x) / (math.pi / 4)) * math.pi / 4
                x, y = float(round(math.cos(angle))), float(round(math.sin(angle)))
        elif length > 1:
            x, y = x / length, y / length
        self._set(x, y)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._follow(event.position())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._follow(event.position())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._set(0.0, 0.0)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QPointF(self.width() / 2.0, self.height() / 2.0)
        r = self._radius()
        p.setPen(QPen(QColor('#777777'), 1.5))
        p.setBrush(QColor('#d8d8d8' if self.isEnabled() else '#eeeeee'))
        if self.digital:
            arm = r / 3.0
            p.drawRoundedRect(center.x() - r, center.y() - arm, 2 * r, 2 * arm, 5, 5)
            p.drawRoundedRect(center.x() - arm, center.y() - r, 2 * arm, 2 * r, 5, 5)
        else:
            p.drawEllipse(center, r, r)
        p.setBrush(QColor(('#1565c0' if self.pos_ != (0.0, 0.0) else '#444444') if self.isEnabled() else '#bbbbbb'))
        reach = r * 0.7 if self.digital else r
        knob = 10 if self.digital else 16
        p.drawEllipse(center + QPointF(self.pos_[0], self.pos_[1]) * reach, knob, knob)


def buttonFunctions():
    """What each button does in rasPyCNC, from the configuration"""
    names = {pycnc_config.BTN_ZERO: "XYZ zero", pycnc_config.BTN_ZEROZ: "Z zero", pycnc_config.BTN_HOME: "Go to zero",
             pycnc_config.BTN_OK: "Run / OK / Stop", pycnc_config.BTN_CANCEL: "Load / Cancel / Pause"}
    for axis, config in (('X', pycnc_config.JOY_XAXIS_MAP), ('Y', pycnc_config.JOY_YAXIS_MAP),
                         ('Z', pycnc_config.JOY_ZAXIS_MAP)):
        for number, mult in zip(config['btns'], config['btnsMult']):
            names.setdefault(number, "%s%s%s" % (axis, '+' if mult > 0 else '-', " slow" if abs(mult) < 1 else ""))
    return names


class JoypadWindow(QWidget):
    def __init__(self, joypad):
        QWidget.__init__(self)
        self.joypad = joypad
        self.setWindowTitle("Joypad emulator")
        layout = QVBoxLayout(self)

        self.controls = QWidget()
        controlsLayout = QVBoxLayout(self.controls)
        controlsLayout.setContentsMargins(0, 0, 0, 0)
        padsLayout = QHBoxLayout()
        self.hats, self.sticks, self.buttons = [], [], []
        for n in range(len(pycnc_config.JOY_HATS)):
            pad = PadWidget(digital=True)
            pad.moved.connect(lambda x, y, n=n: self.joypad.hat(n, x, y))
            self.hats.append(pad)
            self._addPad(padsLayout, pad, "Hat %d" % (n + 1) if n else "Hat")
        for n in range(len(pycnc_config.JOY_AXES)):
            pad = PadWidget()
            pad.moved.connect(lambda x, y, n=n: self.joypad.stick(n, x, y))
            self.sticks.append(pad)
            self._addPad(padsLayout, pad, {0: "Left stick", 1: "Right stick"}.get(n, "Stick %d" % (n + 1)))
        controlsLayout.addLayout(padsLayout)

        grid = QGridLayout()
        functions = buttonFunctions()
        for n in range(len(pycnc_config.JOY_BUTTONS)):
            button = QPushButton("%d\n%s" % (n + 1, functions.get(n, "")))
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.pressed.connect(lambda n=n: self.joypad.button(n, True))
            button.released.connect(lambda n=n: self.joypad.button(n, False))
            self.buttons.append(button)
            grid.addWidget(button, n // 5, n % 5)
        controlsLayout.addLayout(grid)
        layout.addWidget(self.controls)

        bottom = QHBoxLayout()
        self.statusLabel = QLabel()
        bottom.addWidget(self.statusLabel, 1)
        self.plugButton = QPushButton()
        self.plugButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.plugButton.clicked.connect(self.togglePlug)
        bottom.addWidget(self.plugButton)
        layout.addLayout(bottom)
        self.showConnection()

    def _addPad(self, layout, pad, title):
        column = QVBoxLayout()
        column.addWidget(QLabel(title), 0, Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(pad, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addLayout(column)

    def togglePlug(self):
        error = None
        if self.joypad.connected:
            self.joypad.unplug()
        else:
            try:
                self.joypad.plug()
            except JoypadError as e:
                error = str(e)
        self.showConnection()
        if error:
            self.statusLabel.setText(error)

    def showConnection(self):
        connected = self.joypad.connected
        self.controls.setEnabled(connected)
        self.plugButton.setText("Unplug" if connected else "Plug in again")
        self.statusLabel.setText("%s (%s)" % (self.joypad.name, self.joypad.path or "no access to the device")
                                 if connected else "Unplugged")

    def closeEvent(self, event):
        self.joypad.unplug()
        event.accept()


def main():
    parser = argparse.ArgumentParser(description="Joypad emulator for testing rasPyCNC")
    parser.add_argument("--name", default=DEFAULT_NAME, help="name of the virtual device (default: %(default)s)")
    addPlaceArgument(parser)
    args = parser.parse_args()
    joypad = VirtualJoypad(args.name)
    try:
        joypad.plug()
    except JoypadError as e:
        print(e, file=sys.stderr)
        return 1
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Ctrl-C: the kernel removes the device when the process ends
    app = QApplication(sys.argv[:1])
    window = JoypadWindow(joypad)
    window.show()
    placeWindow(window, args.place)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
