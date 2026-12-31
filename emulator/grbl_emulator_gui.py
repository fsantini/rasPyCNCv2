#!/usr/bin/env python3
# rasPyCNCController - Grbl emulator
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
Graphical Grbl emulator. It creates a pseudo terminal (by default linked to /tmp/ttyGRBL) that behaves like a Grbl
board, and shows the machine state, the tool path and the serial traffic.

    python3 emulator/grbl_emulator_gui.py [--link /tmp/ttyGRBL] [--grbl 1.1|0.9] [--no-homing] [--speed 5]
                                          [--area X Y Z] [--probe-z Z]
    python3 raspyCNC.py -p /tmp/ttyGRBL

With --headless, no window is opened (useful for automated tests or to run it on another machine via ssh).
"""

import argparse
import collections
import os
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap  # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout,  # noqa: E402
                               QGroupBox, QHBoxLayout, QLabel, QMainWindow, QPlainTextEdit, QPushButton,
                               QSpinBox, QSplitter, QVBoxLayout, QWidget)  # noqa: E402

from emulator.grbl_core import DEFAULT_SURFACE_Z, DEFAULT_TRAVEL, GrblEmulator  # noqa: E402
from emulator.pty_link import PtyLink  # noqa: E402
from emulator.window_place import addPlaceArgument, placeWindow  # noqa: E402
from emulator.toolpath_style import LIMITS_COLOR, STYLES, segmentStyle, workingArea  # noqa: E402

SPEEDS = [1, 2, 5, 10, 20, 50]
FAST_FACTOR = 10  # while the fast forward button is pressed


def makeEmulator(args):
    x, y, z = args.area
    # the tool starts 10 mm above the surface (so that a probe works immediately), but between the limit switches
    start = (-0.4 * x, -0.3 * y, min(-0.1 * z, max(-0.9 * z, args.probe_z + 10)))
    emulator = GrblEmulator(version=args.grbl, homing=args.homing, time_scale=args.speed, travel=args.area, start=start)
    surface = {'z': args.probe_z, 'sx': 0.0, 'sy': 0.0}
    emulator.probe_surface = lambda x, y: surface['z'] + surface['sx'] * x + surface['sy'] * y
    return emulator, surface


def runHeadless(args):
    emulator, _ = makeEmulator(args)
    emulator.line_listeners.append(lambda d, l: print("%s %s" % ('<-' if d == 'rx' else '->', l)) if args.verbose else None)
    link = PtyLink(emulator, args.link)
    link.open()
    emulator.start()
    print("Grbl %s emulator listening on %s (-> %s)" % (args.grbl, link.path, link.slaveName), flush=True)
    stop = []
    signal.signal(signal.SIGTERM, lambda *a: stop.append(1))
    try:
        while not stop:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    link.close()
    emulator.stop()


STATE_COLORS = {'Idle': '#2e7d32', 'Run': '#1565c0', 'Jog': '#00838f', 'Hold': '#ef6c00', 'Alarm': '#c62828',
                'Home': '#6a1b9a', 'Check': '#5d4037'}

class ToolpathView(QWidget):
    """Top (XY) view of the tool path, drawn incrementally on a pixmap"""

    MARGIN = 20

    def __init__(self, emulator, parent=None):
        QWidget.__init__(self, parent)
        self.emulator = emulator
        self.setMinimumSize(260, 180)
        self.segments = []
        self.index = 0
        self.epoch = None
        self.bounds = None  # xmin, xmax, ymin, ymax
        self.pixmap = None
        self.area = None  # between the limit switches, if they are enabled
        self.snapshot = emulator.snapshot()

    def refresh(self):
        new, self.index, epoch = self.emulator.toolpath_segments(self.index)
        self.snapshot = self.emulator.snapshot()
        if epoch != self.epoch:
            self.epoch = epoch
            self.segments = []
            self.bounds = None
            self.index = 0
            new, self.index, _ = self.emulator.toolpath_segments(0)
        area = workingArea(self.snapshot)
        if area != self.area:
            self.area = area
            self.segments.extend(new)
            self.bounds = None
            self._updateBounds(self.segments)
            self._redraw()
        elif new:
            self.segments.extend(new)
            if self._updateBounds(new) or self.pixmap is None:
                self._redraw()
            else:
                self._draw(new)
        self.update()

    def _updateBounds(self, segments):
        pos = self.snapshot['tool']
        xs = [s[0] for s in segments] + [s[3] for s in segments] + [pos[0]]
        ys = [s[1] for s in segments] + [s[4] for s in segments] + [pos[1]]
        if self.area is not None:
            xs += [corner[0] for corner in self.area]
            ys += [corner[1] for corner in self.area]
        b = (min(xs), max(xs), min(ys), max(ys))
        if self.bounds is not None and b[0] >= self.bounds[0] and b[1] <= self.bounds[1] and \
                b[2] >= self.bounds[2] and b[3] <= self.bounds[3]:
            return False
        old = self.bounds or (0, 10, 0, 10)
        xmin, xmax, ymin, ymax = min(old[0], b[0]), max(old[1], b[1]), min(old[2], b[2]), max(old[3], b[3])
        padx = max(5.0, (xmax - xmin) * 0.15)
        pady = max(5.0, (ymax - ymin) * 0.15)
        self.bounds = (xmin - padx, xmax + padx, ymin - pady, ymax + pady)
        return True

    def _transform(self):
        b = self.bounds or (-10, 10, -10, 10)
        w = max(1, self.width() - 2 * self.MARGIN)
        h = max(1, self.height() - 2 * self.MARGIN)
        scale = min(w / (b[1] - b[0]), h / (b[3] - b[2]))
        cx = (b[0] + b[1]) / 2
        cy = (b[2] + b[3]) / 2

        def tr(x, y):
            return QPointF(self.width() / 2 + (x - cx) * scale, self.height() / 2 - (y - cy) * scale)
        return tr, scale

    def resizeEvent(self, event):
        self._redraw()

    def _redraw(self):
        self.pixmap = QPixmap(self.size())
        self.pixmap.fill(QColor('white'))
        self._drawGrid()
        self._draw(self.segments)

    def _drawGrid(self):
        painter = QPainter(self.pixmap)
        tr, scale = self._transform()
        b = self.bounds or (-10, 10, -10, 10)
        step = 10.0
        while step * scale < 25:
            step *= 5 if str(step)[0] == '1' else 2
        painter.setPen(QPen(QColor('#eeeeee'), 1))
        x = (b[0] // step) * step
        while x <= b[1]:
            painter.drawLine(tr(x, b[2]), tr(x, b[3]))
            x += step
        y = (b[2] // step) * step
        while y <= b[3]:
            painter.drawLine(tr(b[0], y), tr(b[1], y))
            y += step
        painter.setPen(QColor('#999999'))
        painter.drawText(5, self.height() - 5, "grid: %g mm (machine coordinates)" % step)
        painter.end()

    def _draw(self, segments):
        if self.pixmap is None:
            return
        painter = QPainter(self.pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        tr, _ = self._transform()
        workZ0 = self.snapshot['origin'][2]
        pens = {name: QPen(QColor(color), 1.5) for name, (_, color) in STYLES.items()}
        pens['rapid'] = QPen(QColor(STYLES['rapid'][1]), 1, Qt.PenStyle.DashLine)
        pens['air'].setWidthF(1)
        pens['probe'].setWidthF(3)
        for s in segments:
            pen = pens[segmentStyle(s, workZ0)]
            painter.setPen(pen)
            p0 = tr(s[0], s[1])
            p1 = tr(s[3], s[4])
            if p0 == p1:
                painter.drawPoint(p0)
            else:
                painter.drawLine(p0, p1)
        painter.end()

    def paintEvent(self, event):
        painter = QPainter(self)
        if self.pixmap is not None:
            painter.drawPixmap(0, 0, self.pixmap)
        else:
            painter.fillRect(self.rect(), QColor('white'))
        tr, _ = self._transform()
        snap = self.snapshot
        if self.area is not None:
            low, high = self.area
            painter.setPen(QPen(QColor(LIMITS_COLOR), 1.5, Qt.PenStyle.DashLine))
            painter.drawRect(QRectF(tr(low[0], high[1]), tr(high[0], low[1])))
        # work origin
        o = tr(snap['origin'][0], snap['origin'][1])
        painter.setPen(QPen(QColor('#555555'), 1))
        painter.drawLine(o + QPointF(-8, 0), o + QPointF(8, 0))
        painter.drawLine(o + QPointF(0, -8), o + QPointF(0, 8))
        painter.drawText(o + QPointF(4, -4), "W0")
        # tool
        p = tr(snap['tool'][0], snap['tool'][1])
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor('#c62828'), 2))
        painter.drawEllipse(p, 6, 6)
        painter.drawLine(p + QPointF(-10, 0), p + QPointF(10, 0))
        painter.drawLine(p + QPointF(0, -10), p + QPointF(0, 10))
        # legend
        painter.setFont(QFont(painter.font().family(), 8))
        y = 14
        limits = [("limit switches", LIMITS_COLOR)] if self.area is not None else []
        for text, color in list(STYLES.values()) + limits:
            painter.setPen(QPen(QColor(color), 3))
            painter.drawLine(QPointF(8, y - 4), QPointF(24, y - 4))
            painter.setPen(QColor('#333333'))
            painter.drawText(QPointF(30, y), text)
            y += 14


def makeView3D(emulator):
    """The 3D view, or None if its packages are not installed"""
    try:
        from emulator.view3d import MachineView3D
    except ImportError as e:
        print("No 3D view (%s). To enable it: pip install -r requirements-emulator.txt" % e)
        return None
    return MachineView3D(emulator)


class EmulatorWindow(QMainWindow):
    def __init__(self, args):
        QMainWindow.__init__(self)
        self.args = args
        self.emulator, self.surface = makeEmulator(args)
        self.log = collections.deque(maxlen=5000)
        self.emulator.line_listeners.append(lambda d, l: self.log.append((d, l)))
        self.link = PtyLink(self.emulator, args.link)
        self.link.open()
        self.emulator.start()
        self.setWindowTitle("Grbl emulator - %s" % self.link.path)
        self._buildUi()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(50)

    def _buildUi(self):
        central = QWidget()
        self.setCentralWidget(central)
        splitter = QSplitter(Qt.Orientation.Vertical)
        self.view = ToolpathView(self.emulator)
        self.view3d = None if self.args.no_3d else makeView3D(self.emulator)

        panel = QVBoxLayout()
        panel.setSpacing(4)
        self.estopButton = QPushButton()
        self.estopButton.setCheckable(True)
        self.estopButton.setMinimumHeight(44)
        self.estopButton.setStyleSheet(
            "QPushButton { font-weight: bold; font-size: 15px; color: white; background: #d50000;"
            " border: 3px solid #ffc400; border-radius: 8px; }"
            "QPushButton:checked { background: #7f0000; }")
        self.estopButton.toggled.connect(self.emergencyStop)
        self.emergencyStop(False)
        panel.addWidget(self.estopButton)

        box = QGroupBox("Connection")
        form = QFormLayout(box)
        self.portLabel = QLabel("%s -> %s" % (self.link.path, self.link.slaveName))
        self.portLabel.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.portLabel.setMinimumWidth(50)  # a long path must not make the window wider
        self.portLabel.setToolTip(self.portLabel.text())
        self.connectButton = QPushButton("Unplug")
        self.connectButton.setToolTip("Simulates a disconnected USB cable")
        self.connectButton.clicked.connect(self.toggleConnection)
        row = QHBoxLayout()
        row.addWidget(self.portLabel, 1)
        row.addWidget(self.connectButton)
        form.addRow(row)
        panel.addWidget(box)

        box = QGroupBox("Machine")
        form = QFormLayout(box)
        self.stateLabel = QLabel()
        self.stateLabel.setStyleSheet("font-weight: bold; color: white; padding: 2px;")
        self.mposLabel = QLabel()
        self.wposLabel = QLabel()
        self.wcoLabel = QLabel()
        self.headLabel = QLabel()
        self.headWorkLabel = QLabel()
        self.surfaceLabel = QLabel()
        for w in (self.headLabel, self.headWorkLabel, self.surfaceLabel):
            w.setToolTip("Where the head really is: Grbl doesn't know the backlash")
        self.infoLabel = QLabel()
        form.setVerticalSpacing(1)
        stateRow = QHBoxLayout()
        stateRow.addWidget(self.stateLabel, 1)
        stateRow.addWidget(QLabel("Above surface:"))
        stateRow.addWidget(self.surfaceLabel)
        for name, w in (("State:", stateRow), ("MPos:", self.mposLabel), ("WPos:", self.wposLabel),
                        ("WCO:", self.wcoLabel),
                        ("Head MPos:", self.headLabel), ("Head WPos:", self.headWorkLabel), ("", self.infoLabel)):
            form.addRow(name, w)
        panel.addWidget(box)

        box = QGroupBox("Settings")
        grid = QGridLayout(box)
        self.versionCombo = QComboBox()
        self.versionCombo.addItems(["1.1", "0.9"])
        self.versionCombo.setCurrentText(self.args.grbl)
        self.homingCheck = QCheckBox("Homing ($22)")
        self.homingCheck.setChecked(self.args.homing)
        self.limitsCheck = QCheckBox("Limit switches ($21)")
        self.limitsCheck.setToolTip("Hard limits: the machine stops with an alarm at the ends of the travel")
        self.limitsCheck.toggled.connect(lambda v: self.emulator.settings.__setitem__(21, 1 if v else 0))
        self.wcoCheck = QCheckBox("WCO in status")
        self.wcoCheck.setChecked(True)
        self.wcoCheck.toggled.connect(lambda v: setattr(self.emulator, 'report_wco', v))
        self.speedCombo = QComboBox()
        self.speedCombo.addItems(["%dx" % s for s in SPEEDS])
        self.speedCombo.setCurrentText("%dx" % self.args.speed if self.args.speed in SPEEDS else "1x")
        self.speed = self.args.speed
        self.speedCombo.currentIndexChanged.connect(self.speedSelected)
        self.fastButton = QPushButton("Hold to go %dx faster" % FAST_FACTOR)
        self.fastButton.setToolTip("The machine returns to the selected speed when the button is released")
        self.fastButton.pressed.connect(self.applySpeed)
        self.fastButton.released.connect(self.applySpeed)
        powerButton = QPushButton("Power cycle")
        powerButton.setToolTip("Restarts Grbl with the selected version and homing setting")
        powerButton.clicked.connect(self.powerCycle)
        row = QHBoxLayout()
        row.addWidget(QLabel("Grbl:"))
        row.addWidget(self.versionCombo, 1)
        row.addWidget(QLabel("Speed:"))
        row.addWidget(self.speedCombo, 1)
        grid.addLayout(row, 0, 0, 1, 2)
        grid.addWidget(self.homingCheck, 1, 0)
        grid.addWidget(self.limitsCheck, 1, 1)
        grid.addWidget(self.wcoCheck, 2, 0)
        grid.addWidget(powerButton, 2, 1)
        grid.addWidget(self.fastButton, 3, 0, 1, 2)
        panel.addWidget(box)

        box = QGroupBox("Probe surface (machine coords)")
        form = QFormLayout(box)
        self.probeZ = QDoubleSpinBox()
        self.probeZ.setRange(-500, 500)
        self.probeZ.setValue(self.surface['z'])
        self.slopeX = QDoubleSpinBox()
        self.slopeY = QDoubleSpinBox()
        for spin in (self.slopeX, self.slopeY):
            spin.setRange(-1, 1)
            spin.setDecimals(4)
            spin.setSingleStep(0.001)
        self.probeZ.valueChanged.connect(lambda v: self.surface.__setitem__('z', v))
        self.slopeX.valueChanged.connect(lambda v: self.surface.__setitem__('sx', v))
        self.slopeY.valueChanged.connect(lambda v: self.surface.__setitem__('sy', v))
        form.addRow("Z at X0 Y0:", self.probeZ)
        row = QHBoxLayout()
        row.addWidget(self.slopeX, 1)
        row.addWidget(QLabel("Y:"))
        row.addWidget(self.slopeY, 1)
        form.addRow("Slope X:", row)
        self.backlash = QDoubleSpinBox()
        self.backlash.setRange(0, 5)
        self.backlash.setDecimals(3)
        self.backlash.setSingleStep(0.01)
        self.backlash.setSuffix(" mm")
        self.backlash.setValue(self.emulator.z_backlash)
        self.backlash.valueChanged.connect(lambda v: setattr(self.emulator, "z_backlash", v))
        form.addRow("Z backlash:", self.backlash)
        panel.addWidget(box)

        box = QGroupBox("Faults and controls")
        grid = QGridLayout(box)
        self.errorCode = QSpinBox()
        self.errorCode.setRange(1, 99)
        self.errorCode.setValue(20)
        errorButton = QPushButton("Error on next line")
        errorButton.clicked.connect(lambda: self.emulator.inject_error(self.errorCode.value()))
        alarmButton = QPushButton("Hard limit alarm")
        alarmButton.clicked.connect(lambda: self.emulator.trigger_alarm(1))
        resetButton = QPushButton("Spontaneous reset")
        resetButton.clicked.connect(self.emulator.soft_reset)
        holdButton = QPushButton("Feed hold")
        holdButton.clicked.connect(self.emulator.feed_hold)
        startButton = QPushButton("Cycle start")
        startButton.clicked.connect(self.emulator.cycle_start)
        clearButton = QPushButton("Clear tool path")
        clearButton.clicked.connect(self.emulator.clear_toolpath)
        grid.addWidget(errorButton, 0, 0)
        grid.addWidget(self.errorCode, 0, 1)
        grid.addWidget(alarmButton, 1, 0)
        grid.addWidget(resetButton, 1, 1)
        grid.addWidget(holdButton, 2, 0)
        grid.addWidget(startButton, 2, 1)
        grid.addWidget(clearButton, 3, 0, 1, 2)
        panel.addWidget(box)
        panel.addStretch(1)

        bottom = QWidget()
        bottomLayout = QVBoxLayout(bottom)
        bottomLayout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        header.addWidget(QLabel("Serial traffic"))
        header.addStretch(1)
        self.showStatus = QCheckBox("show status reports")
        header.addWidget(self.showStatus)
        clearLog = QPushButton("Clear")
        header.addWidget(clearLog)
        bottomLayout.addLayout(header)
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setToolTip("<- received from the host, -> sent by Grbl")
        self.console.setMaximumBlockCount(3000)
        self.console.setFont(QFont("monospace", 9))
        clearLog.clicked.connect(self.console.clear)
        bottomLayout.addWidget(self.console)

        splitter.addWidget(self.view3d or self.view)
        if self.view3d is not None:  # the top view goes in the corner
            bottomSplitter = QSplitter(Qt.Orientation.Horizontal)
            bottomSplitter.addWidget(self.view)
            bottomSplitter.addWidget(bottom)
            bottomSplitter.setSizes([300, 340])
            splitter.addWidget(bottomSplitter)
        else:
            splitter.addWidget(bottom)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([480, 230])
        layout = QHBoxLayout(central)
        layout.addWidget(splitter, 1)
        layout.addLayout(panel)
        self.resize(980, 740)  # next to the other windows of run_simulation.py on a Full HD screen, also at 125%

    def speedSelected(self, index):
        self.speed = SPEEDS[index]
        self.applySpeed()

    def applySpeed(self):
        self.emulator.time_scale = self.speed * (FAST_FACTOR if self.fastButton.isDown() else 1)

    def emergencyStop(self, pressed):
        self.emulator.emergency_stop(pressed)
        self.estopButton.setText("STOPPED - click to release" if pressed else "EMERGENCY STOP")

    def toggleConnection(self):
        if self.link.connected:
            self.link.close()
            self.connectButton.setText("Plug in again")
            self.portLabel.setText("%s (unplugged)" % (self.args.link or "-"))
        else:
            self.emulator.power_cycle()  # the board is powered by USB
            self.link.open()
            self.connectButton.setText("Unplug")
            self.portLabel.setText("%s -> %s" % (self.link.path, self.link.slaveName))

    def powerCycle(self):
        self.emulator.version = self.versionCombo.currentText()
        self.emulator.settings[22] = 1 if self.homingCheck.isChecked() else 0
        if self.emulator.version != '1.1':
            self.emulator.settings[10] = 3
        elif int(self.emulator.settings.get(10, 1)) == 3:
            self.emulator.settings[10] = 1
        self.emulator.power_cycle()

    def refresh(self):
        self.applySpeed()  # Qt doesn't always signal a release outside the button
        lines = []
        while self.log:
            direction, line = self.log.popleft()
            if not self.showStatus.isChecked() and (line.startswith('<') or line == '?'):
                continue
            lines.append(("<- " if direction == 'rx' else "-> ") + line)
        if lines:
            self.console.appendPlainText('\n'.join(lines))
        snap = self.emulator.snapshot()
        state = snap['state'].split(':')[0]
        self.stateLabel.setText(snap['state'] + (" (check mode)" if snap['checkMode'] and state != 'Check' else "")
                                + (" (emergency stop)" if snap['estop'] else ""))
        self.stateLabel.setStyleSheet("font-weight: bold; color: white; padding: 2px; background: %s;"
                                      % STATE_COLORS.get(state, '#555555'))
        fmt = lambda v: "X %.3f  Y %.3f  Z %.3f" % tuple(v)
        self.mposLabel.setText(fmt(snap['mpos']))
        self.limitsCheck.setChecked(snap['limits'])  # the host can change it too
        self.wposLabel.setText(fmt(snap['wpos']))
        self.wcoLabel.setText(fmt(snap['wco']))
        self.headLabel.setText(fmt(snap['head']))
        self.headWorkLabel.setText(fmt(snap['headWork']))
        self.surfaceLabel.setText("%.3f mm" % snap['surface'])
        self.infoLabel.setText("Grbl %s | feed %d | spindle %s | planner %d | lines %d"
                               % (snap['version'], snap['feed'], snap['spindle'], snap['planner'], snap['lines']))
        self.view.refresh()
        if self.view3d is not None:
            self.view3d.refresh()

    def closeEvent(self, event):
        self.timer.stop()
        self.link.close()
        self.emulator.stop()
        event.accept()



def runGui(args):
    app = QApplication(sys.argv[:1])
    window = EmulatorWindow(args)
    window.show()
    placeWindow(window, args.place)
    signal.signal(signal.SIGINT, lambda *a: window.close())
    keepalive = QTimer()  # lets python handle Ctrl-C
    keepalive.timeout.connect(lambda: None)
    keepalive.start(200)
    return app.exec()


def main():
    parser = argparse.ArgumentParser(description="Grbl emulator for testing rasPyCNC")
    parser.add_argument("--link", default="/tmp/ttyGRBL", help="symbolic link to the pseudo terminal (default /tmp/ttyGRBL)")
    parser.add_argument("--grbl", default="1.1", choices=["1.1", "0.9"], help="emulated Grbl version")
    parser.add_argument("--homing", action=argparse.BooleanOptionalAction, default=True,
                        help="homing ($22=1): the machine starts locked and must be homed")
    parser.add_argument("--speed", type=float, default=1, help="simulation speed factor")
    parser.add_argument("--area", type=float, nargs=3, metavar=("X", "Y", "Z"), default=DEFAULT_TRAVEL,
                        help="size of the working area in mm ($130-$132). Default: %g %g %g" % DEFAULT_TRAVEL)
    parser.add_argument("--probe-z", type=float, default=DEFAULT_SURFACE_Z,
                        help="machine Z of the probe surface (the top of the working area is 0). Default: %(default)g")
    addPlaceArgument(parser)
    parser.add_argument("--no-3d", action="store_true", help="only the 2D top view (e.g. if OpenGL doesn't work)")
    parser.add_argument("--headless", action="store_true", help="no window")
    parser.add_argument("-v", "--verbose", action="store_true", help="print the serial traffic (headless mode)")
    args = parser.parse_args()
    if min(args.area) <= 0:
        parser.error("the sizes of --area must be positive")
    if args.headless:
        runHeadless(args)
        return 0
    return runGui(args)


if __name__ == "__main__":
    sys.exit(main())
