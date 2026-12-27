#!/usr/bin/env python3
# rasPyCNCController - touchscreen calibration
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
Calibrates a resistive touchscreen: the user taps some crosses, and the transformation from the raw touch position to
the screen is written to a file, in the format of Qt's QT_QPA_LIBINPUT_TOUCH_MATRIX. It also corrects swapped and
mirrored axes. Must be started without a matrix.

    python3 touch_calibration.py FILE
"""

import os
import sys

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

TARGETS = [(0.12, 0.15), (0.88, 0.15), (0.88, 0.85), (0.12, 0.85)]  # fractions of the screen
CHECK = (0.5, 0.3)  # tapped at the end to verify the result
MAX_ERROR = 0.06
TIMEOUT = 60  # seconds without a touch: give up, so that the program starts even if the touchscreen doesn't work


def _solve3(m, v):
    def det(a):
        return (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1]) - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
                + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))
    d = det(m)
    if abs(d) < 1e-6:
        raise ValueError("the touched points are on a line")
    return [det([[v[r] if c == col else m[r][c] for c in range(3)] for r in range(3)]) / d for col in range(3)]


def fitMatrix(touched, targets):
    """Least squares fit of target = matrix * (x, y, 1). Returns the first two rows as 6 numbers"""
    rows = [(x, y, 1.0) for x, y in touched]
    normal = [[sum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
    result = []
    for axis in range(2):
        result += _solve3(normal, [sum(r[i] * t[axis] for r, t in zip(rows, targets)) for i in range(3)])
    return result


def applyMatrix(m, point):
    x, y = point
    return m[0] * x + m[1] * y + m[2], m[3] * x + m[4] * y + m[5]


def error(m, touched, target):
    x, y = applyMatrix(m, touched)
    return max(abs(x - target[0]), abs(y - target[1]))


class CalibrationWidget(QWidget):
    def __init__(self, path, parent=None):
        QWidget.__init__(self, parent)
        self.path = path
        self.saved = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.close)
        self.restart("")

    def restart(self, message):
        self.message = message
        self.touched = []
        self.matrix = None
        self.timer.start(TIMEOUT * 1000)
        self.update()

    def target(self):
        return CHECK if self.matrix else TARGETS[len(self.touched)]

    def mousePressEvent(self, event):  # Qt also generates mouse events for the touches
        pos = event.position()
        self.addTouch((pos.x() / self.width(), pos.y() / self.height()))

    def addTouch(self, point):
        self.timer.start(TIMEOUT * 1000)
        if self.matrix:
            if error(self.matrix, point, CHECK) > MAX_ERROR:
                self.restart("That didn't match. Please try again")
                return
            self.save()
            self.close()
            return
        self.touched.append(point)
        if len(self.touched) == len(TARGETS):
            try:
                matrix = fitMatrix(self.touched, TARGETS)
            except ValueError:
                matrix = None
            if matrix is None or max(error(matrix, p, t) for p, t in zip(self.touched, TARGETS)) > MAX_ERROR:
                self.restart("The touches were not precise enough. Please try again")
                return
            self.matrix = matrix
        self.update()

    def save(self):
        with open(self.path + ".new", "w") as f:
            f.write(" ".join("%.6f" % value for value in self.matrix) + "\n")
        os.replace(self.path + ".new", self.path)
        self.saved = True

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        painter.setPen(QPen(Qt.GlobalColor.white, 2))
        text = "Touchscreen calibration\nTap the center of the cross (%d of %d)" % (
            len(self.touched) + 1, len(TARGETS) + 1)
        if self.message:
            text += "\n" + self.message
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)
        x, y = self.target()
        center = QPointF(x * self.width(), y * self.height())
        painter.setPen(QPen(Qt.GlobalColor.yellow, 3))
        painter.drawLine(center - QPointF(16, 0), center + QPointF(16, 0))
        painter.drawLine(center - QPointF(0, 16), center + QPointF(0, 16))


def main():
    if len(sys.argv) < 2:
        sys.exit("Usage: touch_calibration.py FILE")
    app = QApplication(sys.argv)
    widget = CalibrationWidget(sys.argv[1])
    widget.showFullScreen()
    app.exec()
    return 0 if widget.saved else 1


if __name__ == "__main__":
    sys.exit(main())
