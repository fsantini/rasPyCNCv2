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
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QMessageBox, QWidget

import pycnc_config
from ProbeWidget.probeWidget_ui import Ui_probeWidget
from gcode.GrblWriter import ZCompensation
from pyJoy.JoyEvdev import JoyEvdevUIEventGenerator
from string_format import config_string_format


class ProbeWidget(Ui_probeWidget, QWidget):

    exit_event = Signal()
    error_event = Signal(object)

    def __init__(self, worker, parent=None):
        QWidget.__init__(self, parent)
        self.setupUi(self)
        self.worker = worker
        self.grblWriter = None
        self.busy = False
        self.bBox = None
        self.title = self.titleLabel.text()
        self.BackButton.setText(config_string_format(self.BackButton.text()))
        self.joy = JoyEvdevUIEventGenerator(self)
        self.joy.event_cancel.connect(self.back)
        self.BackButton.clicked.connect(self.back)
        self.ZProbeButton.clicked.connect(self.zProbeEvent)
        self.GridProbeButton.clicked.connect(self.gridProbeEvent)
        self.BacklashButton.clicked.connect(self.backlashEvent)
        self.setBBox(None)

    def startJoy(self):
        self.joy.start()

    def stopJoy(self):
        self.joy.stop()

    def setGrbl(self, grblWriter):
        self.grblWriter = grblWriter
        self.showBacklash()

    def back(self):
        if not self.busy:
            self.exit_event.emit()

    # ---------------------------------------------------------------- information

    def setBBox(self, bBox):
        """The bounding box of the loaded file (its X and Y are the area of the grid), or None"""
        self.bBox = bBox
        self.GridProbeButton.setEnabled(bBox is not None and not self.busy)
        if bBox is None:
            self.gridLabel.setText("Load a file to probe its area")
            return
        grid = ZCompensation(*self.gridArea())
        # the last row and column can be beyond the box
        self.gridLabel.setText("X: %.1f to %.1f mm\nY: %.1f to %.1f mm\n%d x %d = %d points" % (
            grid.xPoints[0], grid.xPoints[-1], grid.yPoints[0], grid.yPoints[-1],
            grid.nPointsX, grid.nPointsY, len(grid.getProbePoints())))

    def gridArea(self):
        low, high = self.bBox
        return (low[0], high[0]), (low[1], high[1]), pycnc_config.PROBING_SPACING

    def showBacklash(self):
        backlash = self.grblWriter.backlash
        if backlash is None:
            self.backlashLabel.setText("Not measured")
        else:
            self.backlashLabel.setText("Stored: %.3f mm (down to up)\n%.3f mm (up to down)" % backlash)

    # ---------------------------------------------------------------- probing

    def setBusy(self, busy, message=None):
        self.busy = busy
        self.titleLabel.setText(message if busy else self.title)
        for button in (self.ZProbeButton, self.BacklashButton, self.BackButton):
            button.setEnabled(not busy)
        self.GridProbeButton.setEnabled(not busy and self.bBox is not None)

    def runTask(self, message, fn, on_done=None):
        """Runs a blocking grbl operation in the worker thread, disabling the controls meanwhile"""
        if self.grblWriter is None or self.busy:
            return
        self.setBusy(True, message)
        grbl = self.grblWriter

        def task():
            grbl.wait_idle()  # the last jog may still be running
            return fn(grbl)

        def done(result):
            self.setBusy(False)
            if on_done is not None:
                on_done(result)

        def failed(e):
            self.setBusy(False)
            self.error_event.emit(e)

        self.worker.submit(task, on_done=done, on_error=failed)

    def probeFailed(self):
        res = QMessageBox.warning(self, "Error probing", "Error probing!\nUnlock the machine ($X)?",
                                  QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if res == QMessageBox.StandardButton.Yes:
            self.runTask("Unlocking...", lambda grbl: (grbl.unlock(), grbl.update_position()))

    def zProbeEvent(self):
        def probe(grbl):
            currentZ = grbl.probe_z_offset()
            if currentZ is not None:
                # go back to the starting height. Wait for the end of the move before reading the position
                grbl.do_command("G0 Z%.4f" % -currentZ, wait=True)
                grbl.update_position()
            return currentZ

        def done(currentZ):
            if currentZ is None:
                self.probeFailed()

        self.runTask("Probing...", probe, done)

    def gridProbeEvent(self):
        if self.bBox is None:
            return
        area = self.gridArea()

        def probe(grbl):
            res = grbl.probe_grid(*area)
            if res:
                grbl.compensate_z(True)
            grbl.update_position()
            return res

        def done(res):
            if not res:
                self.probeFailed()

        self.runTask("Grid probing...", probe, done)

    def backlashEvent(self):
        def measure(grbl):
            result = grbl.measure_z_backlash()
            if result is not None:
                grbl.set_backlash(result.averageUp, result.averageDown)
                grbl.update_position()
            return result

        def done(result):
            if result is None:
                self.probeFailed()
                return
            self.showBacklash()
            QMessageBox.information(
                self, "Z backlash",
                "Average backlash: %.3f mm\n\nDown to up: min %.3f, max %.3f mm\nUp to down: min %.3f, max %.3f mm"
                % (result.average, min(result.up), max(result.up), min(result.down), max(result.down)))

        self.runTask("Measuring the Z backlash...", measure, done)
