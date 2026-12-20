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

# Streams a gcode file to Grbl in its own thread.
# The runner never touches the GUI: it communicates only through signals, which are queued into the GUI thread.
# Requests from the GUI (pause, resume, stop, error decisions) are simple flags polled by the runner loop.

import re
import threading
import time
import traceback

from PySide6.QtCore import QThread, Signal

from gcode.GrblWriter import GrblConnectionError

_decimalRe = re.compile(r"([.])([0-9]+)")


def truncateGCode(gcode):
    # limits numbers to 4 decimal digits
    return _decimalRe.sub(lambda match: "." + match.group(2)[0:4], gcode)


class GCodeRunner(QThread):

    error_event = Signal(object)  # fatal error (e.g. connection lost)
    gcode_error = Signal(int, str, str)  # line index, line, grbl error. The runner waits for errorResponse()
    progress_event = Signal(object)
    stop_event = Signal()
    pause_event = Signal(object)
    end_event = Signal()

    PROGRESS_INTERVAL = 0.1  # s

    def __init__(self, parent=None):
        QThread.__init__(self, parent)
        self.grblWriter = None
        self.gcode = None
        self.stopFlag = False
        self.pauseFlag = False
        self.resumeFlag = False
        self.currentLine = 0
        self.lastSentLine = 0
        self.waitForPause = False
        self._errorDecision = None
        self._errorEvent = threading.Event()

    def setGrbl(self, grblWriter):
        self.grblWriter = grblWriter

    def setGcode(self, gcode):
        self.gcode = gcode
        self.currentLine = 0

    # ---------------------------------------------------------------- requests from the GUI thread

    def resume(self):
        if self.pauseFlag:
            self.resumeFlag = True

    def pause(self):
        if self.waitForPause or self.pauseFlag:
            return
        self.waitForPause = True  # this flag is on when pause was requested, but grbl hasn't cleared the queue yet
        self.pauseFlag = True

    def stop(self):
        self.stopFlag = True
        self._errorDecision = False
        self._errorEvent.set()

    def errorResponse(self, ignore):
        """Answer to a gcode_error signal: True to continue, False to stop the job"""
        self._errorDecision = ignore
        self._errorEvent.set()

    # ---------------------------------------------------------------- runner thread

    def _doStop(self):
        # emergency stop: halt the machine immediately. The connection is then re-established by the main window
        self.grblWriter.emergency_stop()
        self.stop_event.emit()

    def _handleError(self, lineIn):
        lineIndex = min(self.lastSentLine, len(self.gcode) - 1)
        self._errorEvent.clear()
        self._errorDecision = None
        self.gcode_error.emit(lineIndex, self.gcode[lineIndex], lineIn)
        while not self._errorEvent.wait(0.1):
            pass
        return bool(self._errorDecision) and not self.stopFlag

    def _waitAck(self):
        """Waits for the acknowledgement of the last command. Returns False if the job must stop"""
        while True:
            if self.stopFlag:
                return False
            ack, lineIn = self.grblWriter.ack_received()
            if lineIn is not None and ('ALARM' in lineIn or 'error' in lineIn):
                if not self._handleError(lineIn):
                    return False
            if ack:
                return True
            if lineIn is None:
                time.sleep(0.002)

    def run(self):
        try:
            self._run()
        except GrblConnectionError as e:
            if self.stopFlag:
                self.stop_event.emit()
            else:
                self.error_event.emit("Connection lost: %s" % e)
        except Exception as e:
            traceback.print_exc()
            self.error_event.emit("%s" % e)

    def _run(self):
        if self.grblWriter is None or self.gcode is None:
            return
        totLines = len(self.gcode)
        self.pauseFlag = False
        self.stopFlag = False
        self.resumeFlag = False
        self.waitForPause = False

        # make sure we are in absolute positioning when we start. Should be necessary because the gcode file should do it already.
        self.grblWriter.do_command("G90")
        self.grblWriter.do_command("G21")

        lastProgress = 0
        while self.currentLine < totLines:
            if self.stopFlag:
                self._doStop()
                return

            if not self._waitAck():
                self._doStop()
                return

            # check for pause is after check for ack, so we are sure that GRBL is in sync
            if self.pauseFlag:
                if self.waitForPause:
                    self.waitForPause = False  # now pause code is being processed
                    self.grblWriter.wait_motion()
                    self.grblWriter.store_pos()
                    # emit an event when the gcode has picked up with the pause
                    self.pause_event.emit(True)
                if self.resumeFlag:
                    self.grblWriter.resume_pos()
                    self.resumeFlag = False
                    self.pauseFlag = False
                    self.pause_event.emit(False)
                    continue
                # idle loop during pause
                time.sleep(0.05)
                continue

            line = truncateGCode(self.gcode[self.currentLine])
            if "@pause" in line:
                self.currentLine += 1
                self.pause()
                continue

            self.lastSentLine = self.currentLine
            self.grblWriter.do_command_nonblock(line)
            self.currentLine += 1
            now = time.time()
            if now - lastProgress > self.PROGRESS_INTERVAL or self.currentLine == totLines:
                lastProgress = now
                self.progress_event.emit(self.currentLine)

        print("File finished. Waiting for last ack")
        if not self._waitAck():
            self._doStop()
            return

        print("Waiting for motion to finish")
        self.grblWriter.wait_motion_nonblock()
        if not self._waitAck():
            self._doStop()
            return
        self.grblWriter.update_position()
        self.end_event.emit()
