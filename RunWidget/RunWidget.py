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

import os.path

from PySide6.QtCore import Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QWidget

from RunWidget.runWidget_ui import Ui_runWidget
from gcode.GCodeRunner import GCodeRunner
from gcode.GrblWriter import showGrblErrorMessageBox
from paths import imagePath
from pyJoy.JoyEvdev import JoyEvdevUIEventGenerator


class RunWidget(Ui_runWidget, QWidget):

    error_event = Signal(object)
    stop_event = Signal()
    end_event = Signal()
    pause_event = Signal(object)

    def __init__(self, parent=None):
        QWidget.__init__(self, parent)
        self.setupUi(self)
        self.StopButton.setIcon(QIcon(imagePath('stop_btn.png')))
        self.gcode = None
        self.times = None
        self.totalTime = None
        self.runner = None
        self.grblWriter = None
        self.file = ""
        self.running = False
        self.isPaused = False
        self.joy = JoyEvdevUIEventGenerator(self)
        self.PauseButton.clicked.connect(self.pause)
        self.StopButton.clicked.connect(self.stopJob)
        self.joy.event_cancel.connect(self.pause)
        self.joy.event_ok.connect(self.stopJob)
        self.initElements()

    def initElements(self):
        self.estTimeProgress.setMaximum(max(1, int(self.totalTime or 0)))
        self.setTime(self.totalTime or 0)
        self.PauseButton.setEnabled(False)
        self.PauseButton.setText("Pause")
        self.isPaused = False
        self.fileLabel.setText(os.path.basename(self.file))

    def setGrbl(self, grblWriter):
        self.grblWriter = grblWriter

    def setBBox(self, BBox):
        if BBox is None:
            for txt in (self.xMaxBBoxTxt, self.yMaxBBoxTxt, self.zMaxBBoxTxt,
                        self.xMinBBoxTxt, self.yMinBBoxTxt, self.zMinBBoxTxt):
                txt.setText("")
            return

        self.xMinBBoxTxt.setText("%.1f" % BBox[0][0])
        self.yMinBBoxTxt.setText("%.1f" % BBox[0][1])
        self.zMinBBoxTxt.setText("%.1f" % BBox[0][2])

        self.xMaxBBoxTxt.setText("%.1f" % BBox[1][0])
        self.yMaxBBoxTxt.setText("%.1f" % BBox[1][1])
        self.zMaxBBoxTxt.setText("%.1f" % BBox[1][2])

    def runGCode(self, filename, gcode, times, totalTime, bbox):
        if self.grblWriter is None:
            self.error_event.emit("No Grbl writer")
            return

        if self.runner is not None:
            self.runner.wait()  # the previous job is over: make sure its thread is finished before replacing it

        self.file = filename
        self.gcode = gcode
        self.times = times
        self.totalTime = totalTime
        self.initElements()
        self.setBBox(bbox)
        # instantiate GCodeRunner. Its signals are connected to methods of this widget, so they are executed in the GUI thread
        self.runner = GCodeRunner(self)
        self.runner.setGrbl(self.grblWriter)
        self.runner.progress_event.connect(self.setProgress)
        self.runner.error_event.connect(self.runnerError)
        self.runner.gcode_error.connect(self.gcodeError)
        self.runner.end_event.connect(self.runnerEnd)
        self.runner.stop_event.connect(self.runnerStop)
        self.runner.pause_event.connect(self.runnerPause)

        self.PauseButton.setEnabled(True)
        self.runner.setGcode(gcode)
        self.running = True
        self.runner.start()

    # ---------------------------------------------------------------- runner events (GUI thread)

    def runnerError(self, err):
        self.running = False
        self.stopJoy()
        self.error_event.emit(err)

    def gcodeError(self, lineIndex, line, err):
        ignore = showGrblErrorMessageBox(self, lineIndex, line, err)
        if self.runner is not None:
            self.runner.errorResponse(ignore)

    def runnerEnd(self):
        self.running = False
        self.stopJoy()
        self.end_event.emit()

    def runnerStop(self):
        self.running = False
        self.stopJoy()
        self.stop_event.emit()

    def runnerPause(self, pauseFlag):
        self.running = not pauseFlag
        if pauseFlag:
            self.stopJoy()  # the jog widget takes over the joypad
        self.pause_event.emit(pauseFlag)

    # ---------------------------------------------------------------- user requests

    def stopJob(self):
        if self.runner is None or not self.runner.isRunning():
            return
        self.runner.stop()
        # halt the machine immediately, even if the runner is waiting for a response
        self.grblWriter.emergency_stop()

    def resume(self):
        self.isPaused = False
        self.PauseButton.setEnabled(True)
        self.runner.resume()

    def cancelPause(self):
        self.stopJob()

    def pause(self):
        # we are already paused: do nothing
        if self.isPaused or not self.running:
            return

        self.PauseButton.setEnabled(False)
        self.isPaused = True
        self.runner.pause()

    def setTime(self, timeSec):
        timeStr = self.formatTime(timeSec)
        self.estTimeProgress.setFormat(timeStr)
        self.estTimeProgress.setValue(max(0, int(self.estTimeProgress.maximum() - timeSec)))

    def formatTime(self, timeSec):
        hours = int(timeSec / 3600)
        mins = int((timeSec - hours * 3600) / 60)
        secs = timeSec - hours * 3600 - mins * 60

        return "%02d:%02d:%02d" % (hours, mins, secs)

    def setProgress(self, lineNo):
        if not self.times:
            return
        lineNo = min(lineNo, len(self.times) - 1)
        self.setTime(max(0.0, self.totalTime - self.times[lineNo]))

    def startJoy(self):
        self.joy.start()

    def stopJoy(self):
        self.joy.stop()
