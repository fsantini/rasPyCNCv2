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
#
# low-level serial communication with Grbl.
#
# Based in part on code by Will Welch, https://github.com/welch/shapeoko
# Original license:
#
# Permission is hereby granted, free of charge, to any person obtaining
# a copy of this software and associated documentation files (the
# "Software"), to deal in the Software without restriction, including
# without limitation the rights to use, copy, modify, merge, publish,
# distribute, sublicense, and/or sell copies of the Software, and to
# permit persons to whom the Software is furnished to do so, subject to
# the following conditions:
#
# The above copyright notice and this permission notice shall be
# included in all copies or substantial portions of the Software.
#
# Threading model of the Python 3 port:
#   The GrblWriter is used from several threads: the GCodeRunner thread (job streaming), the
#   TaskWorker thread (jogging, probing, homing...) and the GUI thread (real-time commands only).
#   - every command/response transaction runs while holding self._lock (re-entrant), so two
#     threads can never interleave their writes and steal each other's "ok";
#   - single-byte real-time commands (soft reset, jog cancel) only take self._write_lock, so they
#     can be sent immediately even while another thread waits for a response;
#   - signals are emitted from whichever thread runs the command. Receivers are QObjects living in
#     the GUI thread, so Qt queues the calls into the GUI thread.
#   Methods that wait for the machine (do_command, probing, homing...) must NOT be called from the
#   GUI thread: use gcode.TaskWorker.

import glob
import json
import math
import os
import re
import threading
import time
from bisect import bisect_right

from PySide6.QtCore import QObject, Signal

import pycnc_config
from gcode.GCodeAnalyzer import GCodeAnalyzer
from gcode.GridCompensation import Arc, Line, radiusCenter, splitPath
from gcode.GrblErrors import GrblAlarmDict, GrblErrorDict


class GrblHomingError(Exception):
    """Grbl refused or interrupted a homing cycle, or refused to unlock. The text is Grbl's answer"""
    pass


class GrblConnectionError(Exception):
    """The connection to Grbl was lost or closed while waiting for a response"""
    pass


def suppressGCode(gcodeLine, toSuppress):
    gcodefinder = re.compile(toSuppress + '(?![0-9.])[^MG]*', re.I)  # suppress M6 but not M66, even when it's M6G0, for example
    return gcodefinder.sub('', gcodeLine)


def suppressAllInvalidGCodes(gcodeline):
    for gcode in pycnc_config.SUPPRESS_GCODE:
        gcodeline = suppressGCode(gcodeline, gcode)
    return gcodeline


def grblErrorDescription(err):
    m = re.search(r'error:\s*([0-9]+)', err)
    if m is not None:
        errno = int(m.group(1))
        if errno in GrblErrorDict:
            return GrblErrorDict[errno]
    m = re.search(r'ALARM:\s*([0-9]+)', err)
    if m is not None:
        return GrblAlarmDict.get(int(m.group(1)))
    return None


def showGrblErrorMessageBox(widget, lnum, line, err):
    """Asks the user what to do about an error in a gcode line. Returns True if the error should be ignored.
    Must be called from the GUI thread."""
    from PySide6.QtWidgets import QMessageBox
    message = "Error in GCode at line\n#%d: %s\n%s" % (lnum + 1, line.strip(), err.strip())
    errmsg = grblErrorDescription(err)
    if errmsg is not None:
        message += '\n' + errmsg
    res = QMessageBox.critical(widget, "GCode error", message,
                               QMessageBox.StandardButton.Abort | QMessageBox.StandardButton.Ignore)
    return res == QMessageBox.StandardButton.Ignore


def readConfigLine(line):
    # a config line is $key=value (comment)
    match = re.match(r"\$([0-9]+)\s*=\s*([0-9.]+).*", line)
    if match:
        return int(match.group(1)), float(match.group(2))
    return None, None


_posRe = {
    'Machine': re.compile(r'MPos:([-.0-9]+),([-.0-9]+),([-.0-9]+)'),
    'Work': re.compile(r'WPos:([-.0-9]+),([-.0-9]+),([-.0-9]+)'),
}
_wcoRe = re.compile(r'WCO:([-.0-9]+),([-.0-9]+),([-.0-9]+)')
_stateRe = re.compile(r'<([A-Za-z]+)')


def parseStatus(res):
    """Parses a Grbl status report (0.9 or 1.1 format). Returns a dict with keys 'state', 'Machine', 'Work', 'WCO'
    (the positions are None when not reported) or None if the line is not a status report."""
    if res is None or not res.startswith('<'):
        return None
    status = {'status': res, 'state': None, 'Machine': None, 'Work': None, 'WCO': None}
    m = _stateRe.match(res)
    if m:
        status['state'] = m.group(1)
    for key, regex in _posRe.items():
        m = regex.search(res)
        if m:
            status[key] = (float(m.group(1)), float(m.group(2)), float(m.group(3)))
    m = _wcoRe.search(res)
    if m:
        status['WCO'] = (float(m.group(1)), float(m.group(2)), float(m.group(3)))
    return status


# class to compensate for Z offsets after a grid probe
class ZCompensation:

    def __init__(self, xRangeOrSize, yRangeOrSize, spacing):
        # predefines the grid. Inputs can be ranges (tuple) or sizes
        try:
            self.xrange = (xRangeOrSize[0], xRangeOrSize[1])
        except TypeError:
            # it must be a number, not a range
            self.xrange = (0.0, float(xRangeOrSize))

        try:
            self.yrange = (yRangeOrSize[0], yRangeOrSize[1])
        except TypeError:
            # it must be a number, not a range
            self.yrange = (0.0, float(yRangeOrSize))

        self.spacing = spacing

        # The board doesn't move when the work zero is changed: work coordinates - machine coordinates when it was probed
        self.offset = None  # (x, y), None: the present one
        # height of the point where Z=0 was set, for each coordinate system (default: the first point of the grid)
        self.references = {}

        if self.xrange[0] > self.xrange[1]: self.xrange = (self.xrange[1], self.xrange[0])
        if self.yrange[0] > self.yrange[1]: self.yrange = (self.yrange[1], self.yrange[0])

        self.nPointsX = int(math.ceil((self.xrange[1] - self.xrange[0]) / float(spacing))) + 1
        self.nPointsY = int(math.ceil((self.yrange[1] - self.yrange[0]) / float(spacing))) + 1

        self.xPoints = [(i * spacing + self.xrange[0]) for i in range(self.nPointsX)]
        self.yPoints = [(i * spacing + self.yrange[0]) for i in range(self.nPointsY)]

        self.zValues = [[None for y in range(self.nPointsY)] for x in range(self.nPointsX)]

        # construct point list (serpentine path)
        direction = +1
        self.probePointList = []
        self.probePointIndices = []
        for yInd in range(len(self.yPoints)):
            if direction == 1:
                xIter = range(len(self.xPoints))
            else:
                xIter = range(len(self.xPoints) - 1, -1, -1)
            for xInd in xIter:
                self.probePointList.append((self.xPoints[xInd], self.yPoints[yInd]))
                self.probePointIndices.append((xInd, yInd))
            direction = -direction

    def getProbePoints(self):
        # returns a list of all the X,Y coordinates to probe
        return self.probePointList

    def setZValue(self, index, z, zOffset=0):
        self.zValues[self.probePointIndices[index][0]][self.probePointIndices[index][1]] = z + zOffset

    def isValid(self):
        # check if all the values have been filled
        for zVec in self.zValues:
            if any(z is None for z in zVec):
                return False
        return True

    @staticmethod
    def _findInterpolationIndices(val, vec):
        if val <= vec[0]:
            return (0, 0), (1, 0)
        if val >= vec[-1]:
            return (len(vec) - 1, len(vec) - 1), (1, 0)

        indexAfter = bisect_right(vec, val)
        indexBefore = indexAfter - 1
        weightBefore = (vec[indexAfter] - val) / (vec[indexAfter] - vec[indexBefore])  # the further the point is from the index before, the higher the weight
        weightAfter = 1.0 - weightBefore
        return (indexBefore, indexAfter), (weightBefore, weightAfter)

    def getZValue(self, x, y):
        # bilinear interpolation of the probed Z values
        xInd, xWeight = self._findInterpolationIndices(x, self.xPoints)
        yInd, yWeight = self._findInterpolationIndices(y, self.yPoints)
        z = (self.zValues[xInd[0]][yInd[0]] * xWeight[0] * yWeight[0] +
             self.zValues[xInd[0]][yInd[1]] * xWeight[0] * yWeight[1] +
             self.zValues[xInd[1]][yInd[0]] * xWeight[1] * yWeight[0] +
             self.zValues[xInd[1]][yInd[1]] * xWeight[1] * yWeight[1])
        return z


_prbRe = re.compile(r'\[PRB:([-.0-9]+),([-.0-9]+),([-.0-9]+):1\]')


def _backlashFile():
    folder = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(folder, "raspycnc", "backlash.json")


def loadBacklash():
    """The backlash measured in a previous session: (down to up, up to down), or None"""
    try:
        with open(_backlashFile()) as f:
            data = json.load(f)
        values = (float(data["up"]), float(data["down"]))
        return values if all(abs(v) < 10 for v in values) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def saveBacklash(backlash):
    try:
        os.makedirs(os.path.dirname(_backlashFile()), exist_ok=True)
        with open(_backlashFile(), "w") as f:
            json.dump({"up": backlash[0], "down": backlash[1]}, f)
    except OSError as e:
        print("Cannot store the backlash:", e)


class BacklashResult:
    """up: the measurements (mm) when Z changes from down to up, down: from up to down"""

    def __init__(self, up, down):
        self.up = up
        self.down = down

    @property
    def averageUp(self):
        return sum(self.up) / len(self.up)

    @property
    def averageDown(self):
        return sum(self.down) / len(self.down)

    @property
    def average(self):
        values = self.up + self.down
        return sum(values) / len(values)


# for the backlash compensation
_commentRe = re.compile(r'\(.*?\)|;.*')
_zWordRe = re.compile(r'Z\s*([-+]?[\d.]+)', re.I)
_motionRe = re.compile(r'G0*[0-3](?![\d.])', re.I)
_axisWordRe = re.compile(r'[XYZIJKR]\s*[-+]?[\d.]', re.I)
_axisCommandRe = re.compile(r'G(4|10|28|30|38|43|49|80|92)(?!\d)', re.I)
_probeRe = re.compile(r'G38\.', re.I)
_homeRe = re.compile(r'G(28|30)(?![\d.])', re.I)
_coordinatesRe = re.compile(r'G(10|5[4-9]|92|43|49)(?!\d)', re.I)
_toolLengthRe = re.compile(r'G43\.1(?!\d)', re.I)
_coordinateSystemRe = re.compile(r'G5[4-9](?!\d)', re.I)
_setZeroRe = re.compile(r'G(10|92)(?![\d.])', re.I)
_endRe = re.compile(r'M0*(0|1|2|30)(?!\d)', re.I)  # executed after the movement of the line
_codeRe = re.compile(r'[GM][^GM]*|^[^GM]+', re.I)
_noToolLengthRe = re.compile(r'G49(?!\d)', re.I)


def _failed(response):
    return 'error' in response or 'ALARM' in response


def defaultTransportFactory(path):
    import serial
    return serial.Serial(path, pycnc_config.BAUD, timeout=0.5, dsrdtr=True)


class GrblWriter(QObject):

    position_updated = Signal(object)
    probe_error = Signal()
    grbl_error = Signal(object)

    def __init__(self, serialPattern=None, transportFactory=None):
        QObject.__init__(self)
        self.serialPattern = serialPattern or pycnc_config.SERIAL_PATTERN
        self.transportFactory = transportFactory or defaultTransportFactory
        self.analyzer = GCodeAnalyzer(False)
        self.serial = None
        self.config = {}
        self.g0_feed = pycnc_config.G0_FEED
        self.waitAck = 0
        self.storedPos = None
        self.zCompensation = None
        self.doZCompensation = False
        # With the grid compensation, the Z of the analyzer is that of the file, without compensation. After reading the
        # position from Grbl it is the actual one
        self._zIsActual = True
        self._coordinateSystem = 'G54'
        self._plane = 'G17'

        # Backlash compensation. When Z changes direction, the motor first crosses the backlash with a G0, and the work
        # coordinates are moved by the same amount with the tool length offset (G43.1): otherwise the next absolute
        # Z would undo it. G43.1 isn't stored in the EEPROM. The offset is 0 when the last move was down, and the
        # backlash when it was up, so that errors never add up.
        self.backlash = loadBacklash()  # (down to up, up to down) in mm, or None
        self.doBacklashCompensation = False
        self.zDirection = 0  # of the last Z movement: +1, -1, or 0 if unknown
        self._backlashOffset = 0.0  # the offset that Grbl has now
        self._motion = 0  # last motion mode (G0, G1, G2, G3), None if it is another one
        self._toolLength = 0.0  # G43.1 of the gcode file, to which the offset is added
        self._extremeZ = None  # work Z of the furthest point reached in the current direction
        self._currentZ = None
        self._pendingError = None  # error of a blocking command in do_command_nonblock, for ack_received

        self.restoreWorkCoords = False
        self.checkMode = False
        self.resetting = False
        self.lastStatus = None
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._abort = threading.Event()

    # ---------------------------------------------------------------- low level I/O

    def _write(self, data):
        if isinstance(data, str):
            data = data.encode('ascii', errors='replace')
        ser = self.serial
        if ser is None:
            raise GrblConnectionError("Not connected")
        if pycnc_config.SERIAL_DEBUG:
            print("Serial TX:", data.strip())
        try:
            with self._write_lock:
                ser.write(data)
        except Exception as e:
            raise GrblConnectionError("Serial write failed: %s" % e)

    def _readline(self):
        """Reads one line. Returns "" on timeout. Raises GrblConnectionError if the connection was closed/aborted"""
        if self._abort.is_set():
            raise GrblConnectionError("Connection aborted")
        ser = self.serial
        if ser is None:
            raise GrblConnectionError("Not connected")
        try:
            line = ser.readline()
        except Exception as e:
            if self._abort.is_set() or self.serial is None:
                raise GrblConnectionError("Connection aborted")
            raise GrblConnectionError("Serial read failed: %s" % e)
        line = line.decode('ascii', errors='replace').strip()
        if pycnc_config.SERIAL_DEBUG and line:
            print("Serial RX:", line)
        return line

    def _in_waiting(self):
        ser = self.serial
        if ser is None:
            raise GrblConnectionError("Not connected")
        try:
            return ser.in_waiting
        except Exception as e:
            raise GrblConnectionError("Serial error: %s" % e)

    def is_open(self):
        return self.serial is not None

    # ---------------------------------------------------------------- connection

    # this will actually connect to Grbl. Does not perform homing: see homing_required() and do_homing()
    def open(self):
        with self._lock:
            self.waitAck = 0
            self._pendingError = None
            if self.serialPattern.startswith('emulator:'):
                grbl_paths = [self.serialPattern]  # in-process emulator (dummy mode, tests)
            else:
                grbl_paths = sorted(glob.glob(self.serialPattern))
            if not grbl_paths:
                return False  # Device not existing

            self.checkMode = False
            self._abort.clear()

            try:
                self.serial = self.transportFactory(grbl_paths[0])
                self.serial.reset_input_buffer()
                time.sleep(0.1)
                self._write("\r\n")
                time.sleep(0.1)
                self._write(b"\x18")  # soft reset to get the welcome message
                deadline = time.time() + pycnc_config.SERIAL_CONNECT_TIMEOUT
                grblLine = self._readline()
                while 'Grbl' not in grblLine:
                    if time.time() > deadline:
                        raise GrblConnectionError("No Grbl welcome message")
                    grblLine = self._readline()
                time.sleep(0.3)  # let Grbl send the rest of its startup messages
                self.serial.reset_input_buffer()
                self._grblWasReset()
                self.load_config(grblLine)
                self.analyzer.Reset()
                self.analyzer.fastf = self.g0_feed
                self.sync_position()
                self._refreshOffset()
            except Exception as e:
                print("Could not connect to Grbl:", e)
                self._close_port()
                return False

        self.position_updated.emit(self.analyzer.getPosition())
        return True

    def _close_port(self):
        ser = self.serial
        self.serial = None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass

    def close(self):
        if self.serial is None:
            return
        self._abort.set()  # wake up any thread waiting for a response
        with self._lock:
            self._close_port()
            self.waitAck = 0
        self.position_updated.emit((0, 0, 0))

    def emergency_stop(self):
        """Immediately halt the machine (Grbl soft reset) and close the connection. Safe to call from any thread."""
        try:
            self._write(b"\x18")
        except GrblConnectionError:
            pass
        self.close()

    def reset(self):
        self.resetting = True
        try:
            try:
                self._write(b"\x18")
            except GrblConnectionError:
                pass
            print("Resetting!")
            self.close()
            return self.open()
        finally:
            self.resetting = False

    def homing_required(self):
        return self.config.get(22, 0) == 1

    def is_alarm(self):
        return self.lastStatus is not None and self.lastStatus.get('state') == 'Alarm'

    def unlock(self):
        return self.do_command("$X")

    def do_homing(self):
        """Runs the homing cycle. Returns the machine and work coordinates before homing, so that the caller can
        decide to restore them with restore_coords. Raises GrblHomingError if the cycle fails"""
        x, y, z = self.analyzer.getMachineXYZ()
        oldMachineCoords = (x, y, z - self._backlashOffset)  # of the tool: it will be reached from above
        oldWorkCoords = self.analyzer.getWorkXYZ()

        self._check_homing(self.do_command("$H"))
        self.zDirection = 0
        self._applyOffset(False)
        self.analyzer.Reset()
        self.analyzer.fastf = self.g0_feed
        self.sync_position()
        self.position_updated.emit(self.analyzer.getPosition())
        return oldMachineCoords, oldWorkCoords

    def _check_homing(self, response):
        lines = response.split('\n')
        if lines[-1] == 'ok':
            return
        with self._lock:
            # Grbl resets after an alarm: its welcome message must not be taken for the response to the next command
            time.sleep(0.3)
            self.serial.reset_input_buffer()
        raise GrblHomingError(next((l for l in lines if l.startswith(('error', 'ALARM'))), response))

    def unlock_after_homing(self):
        """Unlocks Grbl after a failed homing cycle. Raises GrblHomingError if it is refused"""
        self._check_homing(self.do_command("$X"))
        self.update_position()

    def restore_coords(self, oldMachineCoords, oldWorkCoords):
        self.do_command("G90")
        self.do_command("G53 G0 Z%.3f" % (oldMachineCoords[2]))
        self.do_command("G53 G0 X%.3f Y%.3f" % (oldMachineCoords[0], oldMachineCoords[1]))
        self.do_command("G10 P0 L20 X%.3f Y%.3f Z%.3f" % tuple(oldWorkCoords))
        self.update_position()

    # ---------------------------------------------------------------- check mode

    def set_check_mode(self, checkMode):
        with self._lock:
            if self.checkMode != checkMode:
                self.do_command('$C', initCommand=True)
                self.checkMode = checkMode
                if not checkMode:
                    # leaving check mode performs a soft reset in Grbl: wait for the welcome message
                    time.sleep(0.5)
                    self.serial.reset_input_buffer()
                    self._grblWasReset()
                    self.sync_position()
                    self._refreshOffset()

    def check_gcode_line(self, line):
        line = suppressAllInvalidGCodes(line.strip())
        if not line or line[0] == '(' or line[0] == ';':
            return True, None
        with self._lock:
            if not self.checkMode:
                self.set_check_mode(True)

            self._write(line + '\n')
            while True:
                res = self._readline()
                r = res.lower()
                if r == 'ok':
                    return True, None
                if r.startswith('error') or r.startswith('alarm'):
                    return False, res

    # ---------------------------------------------------------------- commands

    def read_response(self, until="ok", ignoreInitialize=False):
        """
            read lines from the grbl until the expected matching line appears
            (usually "ok"), or just the first line if until is None.
        """
        result = []

        with self._lock:
            while True:
                line = self._readline()
                if line == "":
                    continue  # timeout: keep waiting (long moves, homing, probing...)

                if line.startswith("error:") or line.startswith("ALARM:"):
                    self.analyzer.undo()
                    result.append(line)
                    if line.startswith("ALARM:"):
                        # an alarm may be followed by other messages (e.g. the ok of the command)
                        time.sleep(0.1)
                        while self._in_waiting() > 0:
                            extra = self._readline()
                            if extra and extra != 'ok':
                                result.append(extra)
                        self.lastStatus = {'state': 'Alarm'}
                    self.grbl_error.emit(line)
                    break

                if line.startswith("Grbl"):
                    if not ignoreInitialize:
                        # a spontaneous reset is detected: restore work coordinates
                        self._grblWasReset()
                        self._applyOffset(False)
                        self.do_command("G10 P0 L20 X%.4f Y%.4f Z%.4f" % (self.analyzer.x, self.analyzer.y, self.analyzer.z))
                        break
                    continue

                if line.startswith('<') and until is not None:
                    continue  # a status report requested by somebody else: not our response

                result.append(line)
                if line == until or until is None:
                    break

        return '\n'.join(result)

    # ---- backlash compensation

    MIN_REVERSAL = 0.001  # mm: smaller Z movements (rounding) are not a change of direction

    def _transaction(self, line):
        self._write(line + '\n')
        return self.read_response()

    def _neededOffset(self):
        if not self.doBacklashCompensation or self.backlash is None or self.zDirection <= 0:
            return 0.0
        # The two directions cross the same gap. With two different values, the tool would drift away by their
        # difference at each cycle: use the average for both
        return round(max(0.0, sum(self.backlash) / 2), 4)

    def _applyOffset(self, moveMotor):
        """Gives Grbl the offset for the current direction. moveMotor: cross the backlash too; otherwise the slack is
        already on the right side, and only the coordinates change. Returns the response"""
        needed = self._neededOffset()
        delta = needed - self._backlashOffset
        if abs(delta) < 1e-6:
            return "ok"
        if moveMotor:
            response = self._transaction("G21 G91 G0 Z%.4f" % delta)
            if _failed(response):
                if 'ALARM' not in response:
                    self._transaction("G91" if self.analyzer.relative else "G90")
                return response
        response = self._transaction("G21 %s G43.1 Z%.4f" % ("G91" if self.analyzer.relative else "G90",
                                                            self._toolLength + needed))
        if _failed(response):
            return response
        if not self.analyzer.metric:
            self._transaction("G20")
        self._backlashOffset = needed
        self.analyzer.zOffset -= delta
        if not moveMotor and self._extremeZ is not None:
            self._extremeZ -= delta
            self._currentZ -= delta
        return "ok"

    def _relabelZ(self):
        """Applies the offset when nothing moves: the work Z of the current position changes"""
        old = self._backlashOffset
        response = self._applyOffset(False)
        self.analyzer.z -= self._backlashOffset - old
        return response

    def _setZ(self, z):
        self._currentZ = self._extremeZ = z

    def _stoppedAt(self, status):
        """The position was read from Grbl. While moving, it isn't the end of the last move"""
        if status['state'] not in ('Run', 'Jog', 'Home', 'Queue', 'Hold'):
            self._setZ(self.analyzer.z)

    def _grblWasReset(self):
        """A reset clears the tool length offset"""
        self.analyzer.zOffset += self._backlashOffset
        self._backlashOffset = self._toolLength = 0.0
        self._motion = 0
        self._coordinateSystem = 'G54'
        self._plane = 'G17'
        self._setZ(None)

    def _knowZ(self, analyzerZ):
        if self._currentZ is None:
            work = None
            if self.doBacklashCompensation:
                self._transaction("G4 P0")  # wait until the machine stops
                work = self.get_status(True)[1]
            self._setZ(work['position'][2] if work is not None else analyzerZ)

    def _beforeZMove(self, target, relative=False, machineCoords=False):
        """Called before a move to the work position target. Returns (response, True if a G0 was sent)"""
        reference = self._extremeZ
        distance = target - reference
        direction = 0
        if self.zDirection == 0:
            if abs(distance) > self.MIN_REVERSAL:
                direction = 1 if distance > 0 else -1
        elif distance * self.zDirection >= 0:
            direction = self.zDirection
        elif abs(distance) > self.MIN_REVERSAL:
            direction = -self.zDirection

        reversal = direction != 0 and self.zDirection == -direction
        if direction != 0:
            self.zDirection = direction
        old = self._backlashOffset
        response = self._applyOffset(reversal)
        if _failed(response):
            return response, reversal
        shift = self._backlashOffset - old
        if machineCoords or (relative and not reversal):  # the end of the move has another work Z now
            target -= shift
            self.analyzer.z -= shift
        self._currentZ = target
        if direction != 0:
            self._extremeZ = target
        return "ok", reversal and shift != 0

    # ---- grid compensation

    def _gridZ(self, x, y):
        """Height of the surface at a work position, relative to the point where Z=0 was set"""
        grid = self.zCompensation
        if grid.offset is None:
            grid.offset = (self.analyzer.xOffset, self.analyzer.yOffset)
        z = grid.getZValue(x - self.analyzer.xOffset + grid.offset[0], y - self.analyzer.yOffset + grid.offset[1])
        return z - grid.references.get(self._coordinateSystem, 0.0)

    def _convertZ(self, actual):
        """Converts the Z of the analyzer to the actual one, or to that of the file"""
        if self.zCompensation is not None and actual != self._zIsActual:
            z = self._gridZ(self.analyzer.x, self.analyzer.y)
            self.analyzer.z += z if actual else -z
        self._zIsActual = actual

    def _zeroWasSet(self, code):
        """Z=0 was set here: from now on, the compensation is relative to this point"""
        system = self._coordinateSystem
        number = re.search(r'P\s*([1-6])', code, re.I)
        if number and not re.search('G92', code, re.I):
            system = 'G%d' % (53 + int(number.group(1)))
        grid = self.zCompensation
        self._zIsActual = True
        grid.references[system] = (self._gridZ(self.analyzer.x, self.analyzer.y) +
                                   grid.references.get(self._coordinateSystem, 0.0))

    def _useZCompensation(self, code, relative, nonblock):
        """Not for the machine coordinates, and not for relative moves outside a job, which are used for jogging"""
        return (self.doZCompensation and self.zCompensation is not None and 'G53' not in code.upper() and
                (nonblock or not relative))

    def _compensatedMove(self, command, code):
        """The lines to send for a movement that must follow the surface, as (line, final work Z or None)"""
        analyzer = self.analyzer
        move = analyzer.lastMovementGCode
        conv = 1.0 if analyzer.metric else 25.4
        start = (analyzer.lastX, analyzer.lastY, analyzer.lastZ)
        end = (analyzer.x, analyzer.y, analyzer.z)

        center = None
        if move.isArc():
            if self._plane != 'G17':
                # vertical arc: move it as it is to the height of its start
                shift = self._gridZ(start[0], start[1])
                if not analyzer.relative:
                    command = _zWordRe.sub("Z%.5f" % ((end[2] + shift) / conv), code)
                return [(command, end[2] + shift if _zWordRe.search(code) else None)]
            radius = re.search(r'R\s*([-+]?[\d.]+)', code, re.I)
            if radius:
                center = radiusCenter(start, end, float(radius.group(1)) * conv, move.g == 2)
            elif move.i or move.j:
                center = (start[0] + move.i * conv, start[1] + move.j * conv)
            if center is None:
                return [(command, None)]  # wrong: Grbl will refuse it
            path = Arc(start, end, center, move.g == 2)
        else:
            path = Line(start, end)

        grid = self.zCompensation
        self._gridZ(start[0], start[1])  # defines grid.offset
        dx, dy = analyzer.xOffset - grid.offset[0], analyzer.yOffset - grid.offset[1]
        points = splitPath(path, self._gridZ, [x + dx for x in grid.xPoints], [y + dy for y in grid.yPoints])

        before, after = [], []
        for other in _codeRe.findall(analyzer.lastNonMovementCodes):
            if other.strip():
                (after if _endRe.match(other) else before).append(other.strip())
        lines = [(' '.join(before), None)] if before else []

        words = " F%.4f" % move.f if move.f is not None else ""
        speed = re.search(r'S\s*[\d.]+', code, re.I)
        if speed and not re.search(r'S\s*[\d.]', analyzer.lastNonMovementCodes, re.I):
            words += " " + speed.group(0)
        decimals = 4 if analyzer.metric else 5
        previous = start
        for x, y, z in points:
            line = "%sG%d" % ("G90 " if analyzer.relative else "", move.g)
            for letter, value in zip("XYZ", (x, y, z)):
                line += " %s%.*f" % (letter, decimals, value / conv)
            if center is not None:
                line += " I%.*f J%.*f" % (decimals, (center[0] - previous[0]) / conv,
                                          decimals, (center[1] - previous[1]) / conv)
            lines.append((line + words, z))
            words = ""
            previous = (x, y, z)
        if analyzer.relative:
            after.insert(0, "G91")
        lines += [(other, None) for other in after]
        return lines

    def _rawMove(self, command, code):
        if not _zWordRe.search(code):
            return [(command, None)]
        if self.analyzer.relative and 'G53' not in code.upper():
            return [(command, self._currentZ + self.analyzer.z - self.analyzer.lastZ)]
        return [(command, self.analyzer.z)]

    def _sendMove(self, command, code, nonblock, rewritten):
        z = self.analyzer.lastZ
        if rewritten:
            z += self._gridZ(self.analyzer.lastX, self.analyzer.lastY)
        self._knowZ(z)
        lines = self._compensatedMove(command, code) if rewritten else self._rawMove(command, code)
        g = self.analyzer.lastMovementGCode.g
        response = "ok"
        for line, z in lines:
            if z is not None:
                response, sentG0 = self._beforeZMove(z, self.analyzer.relative and not rewritten,
                                                     not rewritten and 'G53' in code.upper())
                if _failed(response):
                    break
                if sentG0 and not _motionRe.search(_commentRe.sub('', line)):
                    line = "G%d %s" % (g, line)  # the line relied on the G1, G2... of a previous line
            if nonblock and not rewritten:
                self.waitAck += 1
                self._write(line + '\n')
                return None
            response = self._transaction(line)
            if _failed(response):
                break
        if _failed(response):
            self._setZ(None)
            if rewritten and self.analyzer.relative and 'ALARM' not in response:
                self._transaction("G91")
        return response

    def _sendJog(self, command):
        match = _zWordRe.search(command)
        dz = float(match.group(1)) if match else 0.0
        if dz != 0:
            direction = 1 if dz > 0 else -1
            reversal = self.zDirection == -direction
            self.zDirection = direction
            if abs(self._neededOffset() - self._backlashOffset) > 1e-6:
                self.wait_idle()  # normal gcode is refused while jogging, and jogging during normal gcode
                if reversal:
                    response = self._applyOffset(True)
                else:
                    response = self._relabelZ()
                if _failed(response):
                    return response
                self.wait_idle()
            self._setZ(None)  # until the next update_position: a jog can be cancelled
        return self._transaction(command)

    def _toolLengthCodes(self, command, code):
        """G43.1 and G49 of a file would remove the offset: keep it"""
        if _toolLengthRe.search(code):
            match = _zWordRe.search(code)
            if match:
                conv = 1.0 if self.analyzer.metric else 25.4
                self._toolLength = float(match.group(1)) * conv
                if self._backlashOffset:
                    return _zWordRe.sub("Z%.4f" % ((self._toolLength + self._backlashOffset) / conv), code)
        elif _noToolLengthRe.search(code):
            hadLength, self._toolLength = self._toolLength != 0, 0.0
            if self._backlashOffset:
                if hadLength:
                    self._transaction("G21 G43.1 Z%.4f" % self._backlashOffset)
                    if not self.analyzer.metric:
                        self._transaction("G20")
                return _noToolLengthRe.sub('', code).strip()
        return command

    @staticmethod
    def _isMotion(code):
        return _motionRe.search(code) is not None or re.match(r'\s*[XYZ]', code, re.I) is not None

    def _explicitMotion(self, command, code):
        """The analyzer doesn't see the movement in lines such as "G90 Z0", with a G or M code but not that of the
        movement, which is the one of a previous line: add it, for the analysis only"""
        if self._motion is None or self._isMotion(code) or \
                _axisCommandRe.search(code):
            return command
        axis = _axisWordRe.search(code)
        if axis is None:
            return command
        return "%sG%d %s" % (code[:axis.start()], self._motion, code[axis.start():])

    def _sendPositionCode(self, command, code):
        """Codes that move Z, or change its coordinates, in a way that the analyzer doesn't follow"""
        homing = _homeRe.search(code)
        before = None
        if _probeRe.search(code):
            match = _zWordRe.search(code)
            if match:
                self._knowZ(self.analyzer.z)
                z = float(match.group(1)) * (1.0 if self.analyzer.metric else 25.4)
                distance = z if self.analyzer.relative else z - self._currentZ
                if distance != 0:
                    # no G0 here, it could hit the probe: the probe move itself crosses the backlash
                    self.zDirection = 1 if distance > 0 else -1
                    response = self._relabelZ()
                    if _failed(response):
                        return response
        elif homing and self.doBacklashCompensation:
            self.wait_motion()
            before = self.get_status(True)[0]
        response = self._transaction(command)
        self._setZ(None)
        if _failed(response):
            return response
        if homing:
            self.zDirection = 0
            if before is not None:
                self.wait_motion()
                after = self.get_status(True)[0]
                if after is not None:
                    distance = after['position'][2] - before['position'][2]
                    if abs(distance) > self.MIN_REVERSAL:
                        self.zDirection = 1 if distance > 0 else -1
                self._applyOffset(False)
        touch = _prbRe.search(response)
        if touch is not None:
            self.analyzer.z = float(touch.group(3)) + self.analyzer.zOffset
        elif self.zCompensation is not None:
            system = _coordinateSystemRe.search(code)
            if system:
                self._coordinateSystem = system.group(0).upper()
            self._transaction("G4 P0")
            self.sync_position()  # the analyzer doesn't follow all of these codes
            if _setZeroRe.search(code) and _zWordRe.search(code) and not re.search(r'L\s*2(?!\d)', code, re.I):
                self._zeroWasSet(code)
        return response

    def _send(self, command, initCommand=False, nonblock=False):
        """Analyzes and sends a command. Returns the response, or None if it must be read by ack_received"""
        if command[0] == '$':
            self.analyzer.Analyze(command)
            if command.upper().startswith('$J='):
                return self._sendJog(command)
            self._write(command + '\n')
            return self.read_response(ignoreInitialize=initCommand)

        code = _commentRe.sub('', command)
        rewritten = self._toolLengthCodes(command, code)
        if rewritten != command:
            command = code = rewritten
            if not command:
                return "ok"
        system = _coordinateSystemRe.search(code)
        if system and _axisWordRe.search(code) and not _axisCommandRe.search(code) and (
                self.doBacklashCompensation or self.zCompensation is not None):
            # G54 G0 X0: the movement is in the new coordinates
            response = self._send(system.group(0))
            if _failed(response):
                return response
            command = code = _coordinateSystemRe.sub('', code).strip()

        for plane in re.findall(r'G1[789](?![\d.])', code, re.I):
            self._plane = plane.upper()
        explicit = self._explicitMotion(command, code)
        explicitCode = _commentRe.sub('', explicit)
        hasAxes = _axisWordRe.search(code) is not None
        positionCode = _probeRe.search(code) or _homeRe.search(code) or _coordinatesRe.search(code)
        compensated = False
        if positionCode:
            self._convertZ(True)
        elif hasAxes and self._isMotion(explicitCode):
            modes = re.findall(r'G9([01])(?![\d.])', code)
            relative = modes[-1] == '1' if modes else self.analyzer.relative
            compensated = self._useZCompensation(code, relative, nonblock)
            self._convertZ(not compensated)
        self.analyzer.Analyze(explicit)
        if re.search(r'G(38|80)', code, re.I):
            self._motion = None
        if self.analyzer.lastMovementGCode is not None:
            self._motion = self.analyzer.lastMovementGCode.g
            if hasAxes:  # not for a line like "G1 F500"
                return self._sendMove(command, code, nonblock, compensated)
        elif positionCode and (self.doBacklashCompensation or self.zCompensation is not None or not nonblock or
                               not _coordinatesRe.search(code)):
            return self._sendPositionCode(command, code)
        if nonblock:
            self.waitAck += 1
            self._write(command + '\n')
            return None
        self._write(command + '\n')
        return self.read_response(ignoreInitialize=initCommand)

    def set_backlash(self, up, down):
        """Stores the measured backlash (mm), also for the next sessions"""
        with self._lock:
            self.backlash = (up, down)
            saveBacklash(self.backlash)
            self._refreshOffset()

    def compensate_backlash(self, status=True):
        """Turns the compensation on or off. The machine must be idle"""
        with self._lock:
            self.doBacklashCompensation = bool(status) and self.backlash is not None
            self._refreshOffset()
        self.position_updated.emit(self.analyzer.getPosition())

    def _refreshOffset(self):
        # in alarm state Grbl refuses the command: it is sent before the next Z movement
        if self.serial is not None and not self.is_alarm() and not self.checkMode:
            self._relabelZ()

    # ---- sending

    def do_command(self, gcode, wait=False, initCommand=False):
        """
            send the command to grbl, read the response and return it.
            if wait=True, wait for the stepper motion to complete before returning.
        """
        command = suppressAllInvalidGCodes(gcode.strip())
        if not command or command[0] == '(':
            return ""

        with self._lock:
            response = self._send(command, initCommand)
            if wait:
                self.wait_motion()

        self.position_updated.emit(self.analyzer.getPosition())
        return response

    def do_command_nonblock(self, gcode):
        # run a command but don't wait
        command = suppressAllInvalidGCodes(gcode.strip())
        if not command or command[0] == '(' or command[0] == ';':
            return
        with self._lock:
            # Usually only writes the line. When it must be rewritten (Z compensation) or preceded by other commands
            # (backlash), those are blocking
            response = self._send(command, nonblock=True)
            if response is not None and _failed(response):
                self._pendingError = next(l for l in response.split('\n') if _failed(l))
        self.position_updated.emit(self.analyzer.getPosition())

    def ack_received(self):
        """Polls for the acknowledgement of the commands sent with do_command_nonblock. Never blocks.
        Returns (ack, line): ack is True when no more commands are waiting for an acknowledgement."""
        with self._lock:
            if self._pendingError is not None:
                line, self._pendingError = self._pendingError, None
                return self.waitAck == 0, line

            if self.waitAck == 0:
                return True, None  # no commands in the pipeline

            # there is no serial to be received, return false
            if not self._in_waiting() > 0:
                return False, None

            line = self._readline()

            if line.startswith("Grbl"):
                # coordinates were reset
                self.restoreWorkCoords = True
                return False, line

            if line.startswith("error:") or line.startswith("ALARM:"):
                self.analyzer.undo()
                self._setZ(None)
                self.grbl_error.emit(line)
                if line.startswith("ALARM:"):
                    self.lastStatus = {'state': 'Alarm'}
                self.waitAck -= 1
                return self.waitAck == 0, line

            if line == "ok":
                self.waitAck -= 1
                if self.waitAck == 0:
                    if self.restoreWorkCoords:  # coordinates need to be restored
                        print("Restoring work coordinates")
                        self._grblWasReset()
                        self._applyOffset(False)
                        self.do_command("G10 P0 L20 X%.4f Y%.4f Z%.4f" % (self.analyzer.x, self.analyzer.y, self.analyzer.z))
                        self.restoreWorkCoords = False
                    return True, line
                return False, line

            # something was received, but was not error or ok, so no ack
            return False, line

    def wait_motion(self):
        """
        force grbl to wait until all motion is complete.
        """
        # the gcode dwell command as implemented by grbl includes a
        # stepper-motor sync prior to beginning the dwell countdown.
        # use it to force a pause-until-caught-up.
        self.do_command("G4 P0")

    def wait_motion_nonblock(self):
        self.do_command_nonblock("G4 P0")

    def load_config(self, grblLine=None):
        # query GRBL for the configuration
        conf = self.do_command("$$", initCommand=True)
        self.config = {}
        if grblLine is not None:
            # this is the Grbl welcome message
            m = re.search(r'Grbl ([0-9]+)\.([0-9]+)(.?)', grblLine)
            if m is not None:
                self.config['Major'] = int(m.group(1))
                self.config['Minor'] = int(m.group(2))
                self.config['Revision'] = m.group(3)
        self.config.setdefault('Major', 0)
        self.config.setdefault('Minor', 0)
        for confLine in conf.split("\n"):
            key, val = readConfigLine(confLine)
            if key is not None:
                self.config[key] = val

        if 110 in self.config:  # $110 in grbl is max x rate
            self.g0_feed = self.config[110]

    def store_pos(self):
        if self.doZCompensation:
            self._convertZ(False)
        self.storedPos = {
            'Position': self.analyzer.getPosition(),
            'f': self.analyzer.f,
            'relative': self.analyzer.relative,
            'metric': self.analyzer.metric,
        }

    def resume_pos(self):
        # go back to the stored position
        safeZ = self.analyzer.maxZ
        xyz = self.storedPos['Position']
        with self._lock:
            self.do_command("G90")  # go to abs positioning
            self.do_command("G21")  # go to metric
            self.do_command("G0 Z%.4f" % safeZ)  # move to safe Z
            self.do_command("G0 X%.4f Y%.4f" % (xyz[0], xyz[1]))  # move to XY
            self.do_command("G1 Z%.4f F%.4f" % (xyz[2], self.storedPos['f']))  # move to Z using previous F

            # we are now in absolute metric: convert to relative/imperial if needed
            if self.storedPos['relative']:
                self.do_command("G91")

            if not self.storedPos['metric']:
                self.do_command("G20")

    # ---------------------------------------------------------------- status

    def _query_status(self):
        """Sends a status request and returns the parsed status report, or None"""
        with self._lock:
            self._write('?')  # no newline needed
            deadline = time.time() + 2.0
            while time.time() < deadline:
                line = self._readline()
                status = parseStatus(line)
                if status is not None:
                    self.lastStatus = status
                    return status
        return None

    def _query_work_offset(self):
        """Returns the total work coordinate offset (machine = work + offset), using $G and $#"""
        with self._lock:
            modal = self.do_command("$G")
            m = re.search(r'G5[4-9]', modal)
            wcs = m.group(0) if m else 'G54'
            params = self.do_command("$#")
        offsets = {}
        for m in re.finditer(r'\[(G5[4-9]|G92|TLO):([-.0-9]+)(?:,([-.0-9]+),([-.0-9]+))?\]', params):
            if m.group(1) == 'TLO':
                offsets['TLO'] = (0.0, 0.0, float(m.group(2)))
            else:
                offsets[m.group(1)] = (float(m.group(2)), float(m.group(3)), float(m.group(4)))
        total = [0.0, 0.0, 0.0]
        for key in (wcs, 'G92', 'TLO'):
            if key in offsets:
                total = [t + o for t, o in zip(total, offsets[key])]
        return tuple(total)

    def get_status(self, getBothStatuses=False):
        # status is: <Idle,MPos:10.000,-5.000,2.000,WPos:0.000,0.000,0.000,Buf:0,RX:0,Ln:0,F:0.> (Grbl 0.9)
        # or <Idle|MPos:10.000,-5.000,2.000|FS:0,0> (Grbl 1.1, which only gives either machine or work pos!)
        status = self._query_status()

        def makeStatus(stype, position):
            return {'status': status['status'], 'state': status['state'], 'type': stype, 'position': position}

        if status is None or (status['Machine'] is None and status['Work'] is None):
            return (None, None) if getBothStatuses else None

        if not getBothStatuses:
            if status['Machine'] is not None:
                return makeStatus('Machine', status['Machine'])
            return makeStatus('Work', status['Work'])

        machine = status['Machine']
        work = status['Work']
        if machine is None or work is None:
            offset = status['WCO']
            if offset is None:
                offset = self._query_work_offset()
            if machine is None:
                machine = tuple(w + o for w, o in zip(work, offset))
            else:
                work = tuple(m - o for m, o in zip(machine, offset))
        return makeStatus('Machine', machine), makeStatus('Work', work)

    def sync_position(self):
        """Reads both the machine and the work position from Grbl and syncs the analyzer (including offsets)"""
        machineStatus, workStatus = self.get_status(True)
        if machineStatus is not None:
            self.analyzer.syncStatusWithGrbl(machineStatus, workStatus)
            self._zIsActual = True
            self._stoppedAt(machineStatus)

    def get_work_position(self):
        status = self.get_status()
        if status is None:
            return None
        if status['type'] == 'Work':
            return status['position']
        return (status['position'][0] + self.analyzer.xOffset,
                status['position'][1] + self.analyzer.yOffset,
                status['position'][2] + self.analyzer.zOffset)

    def wait_idle(self, timeout=60.0, pollInterval=0.05):
        """Polls the status until the machine is not moving anymore (needed in Grbl 1.1 after a jog, because
        gcode commands such as G4 are refused in the Jog state). Returns the last status."""
        deadline = time.time() + timeout
        status = None
        while time.time() < deadline:
            status = self._query_status()
            if status is not None and status['state'] not in ('Run', 'Jog', 'Home', 'Queue'):
                break
            time.sleep(pollInterval)
        return status

    def update_position(self):
        pos = self.get_status()
        if pos is None: return
        self.analyzer.syncStatusWithGrbl(pos)
        self._zIsActual = True
        self._stoppedAt(pos)
        self.position_updated.emit(self.analyzer.getPosition())

    # ---------------------------------------------------------------- probing

    def do_probe(self):
        """Probes down. Returns (dx, dy, dz) between the start and the touch point and the touch point in work
        coordinates, or (None, None) if probing failed"""
        with self._lock:
            self.wait_motion()  # the starting position must be reached before reading it
            initial = self.get_work_position()
            if initial is None:
                self.probe_error.emit()
                return None, None
            probeResponse = self.do_command("G38.2 Z%.3f F%.3f" % (-math.fabs(pycnc_config.PROBING_DISTANCE),
                                                                   pycnc_config.PROBING_FEED))  # probe z

            if 'ALARM' in probeResponse or 'error' in probeResponse:
                self.probe_error.emit()
                return None, None

            self.update_position()  # the analyzer doesn't know where the probe stopped
            end = self.analyzer.getWorkXYZ()
            delta = tuple(e - i for e, i in zip(end, initial))
            print("Probe position:", end, "delta:", delta)
            return delta, end

    def probe_z_offset(self):
        """Probes the Z height and sets Z=0 at the touch point. Returns the (negative) distance travelled, or None"""
        with self._lock:
            wasZComp = self.doZCompensation
            self.compensate_z(False)
            try:
                self.do_command("G90")  # absolute positioning
                self.do_command("G21")
                self.do_command("G10 P0 L20 Z0")  # set current z to 0
                delta, end = self.do_probe()
                if delta is None:
                    return None
                self.do_command("G10 P0 L20 Z0")  # set Z=0 on piece
            finally:
                self.doZCompensation = wasZComp  # restore Z compensation
            return delta[2]

    def probe_grid(self, xRange, yRange, spacing):
        with self._lock:
            wasZComp = self.doZCompensation
            self.compensate_z(False)
            try:
                zCompensation = ZCompensation(xRange, yRange, spacing)
                self.do_command("G90")
                self.do_command("G21")
                self.wait_motion()
                self.sync_position()
                zCompensation.offset = (self.analyzer.xOffset, self.analyzer.yOffset)
                probePoints = zCompensation.getProbePoints()
                self.do_command("G0 X%.4f Y%.4f" % probePoints[0])  # move to first probe point
                firstZ = self.probe_z_offset()  # Z=0 is now on the first probe point
                if firstZ is None:
                    return False
                safeZ = -firstZ
                zCompensation.setZValue(0, 0.0)
                for pointIndex in range(1, len(probePoints)):
                    # move to next probe point
                    self.do_command("G0 Z%.4f" % safeZ)  # move to safe height
                    self.do_command("G0 X%.4f Y%.4f" % probePoints[pointIndex])  # move to probe point
                    delta, touch = self.do_probe()
                    if delta is None:
                        return False
                    zCompensation.setZValue(pointIndex, touch[2])  # height relative to the first point

                self.do_command("G0 Z%.4f" % safeZ, wait=True)  # move to safe height
                self.zCompensation = zCompensation
                return True
            finally:
                self.doZCompensation = wasZComp

    def _probe_to(self, command, z):
        """G38.x to the work position z. Returns the machine Z where the probe changed, or None"""
        response = self.do_command("%s Z%.3f F%.3f" % (command, z, pycnc_config.PROBING_FEED))
        match = _prbRe.search(response)
        if match is None or 'ALARM' in response or 'error' in response:
            return None
        return float(match.group(3))

    def measure_z_backlash(self, cycles=None):
        """Lowers Z until the probe touches, then for each cycle raises it until the probe opens and lowers it until it
        touches again. The motor must cross the backlash each time before the tool moves. At the end Z goes back to the
        starting height. The work zero doesn't change. Returns a BacklashResult, or None if probing failed"""
        LIFT = 0.1  # mm beyond the opening point: the contact must surely be open, or Grbl refuses to probe down
        cycles = cycles or pycnc_config.BACKLASH_CYCLES
        distance = math.fabs(pycnc_config.BACKLASH_DISTANCE)
        with self._lock:
            wasZComp = self.doZCompensation
            self.compensate_z(False)
            wasBacklash = self.doBacklashCompensation
            self.doBacklashCompensation = False
            try:
                self.do_command("G90")
                self.do_command("G21")
                self.wait_motion()
                self._refreshOffset()
                machine, work = self.get_status(True)
                if machine is None:
                    self.probe_error.emit()
                    return None
                startZ = work['position'][2]
                offset = machine['position'][2] - startZ

                touch = self._probe_to("G38.2", startZ - math.fabs(pycnc_config.PROBING_DISTANCE))
                up, down = [], []
                for _ in range(cycles):
                    if touch is None:
                        break
                    opened = self._probe_to("G38.4", touch - offset + distance)
                    if opened is None:
                        touch = None
                        break
                    up.append(opened - touch)
                    self.do_command("G1 Z%.3f F%.3f" % (opened - offset + LIFT, pycnc_config.PROBING_FEED))
                    touch = self._probe_to("G38.2", opened - offset - distance)
                    if touch is not None:
                        down.append(opened - touch)
                if touch is None:
                    self.probe_error.emit()
                    return None
                self.do_command("G0 Z%.4f" % startZ, wait=True)
                self.update_position()
                print("Z backlash, down to up:", up, "up to down:", down)
                return BacklashResult(up, down)
            finally:
                self.doZCompensation = wasZComp
                self.doBacklashCompensation = wasBacklash
                self._refreshOffset()

    def compensate_z(self, status=True):
        with self._lock:
            self._convertZ(True)
            self.doZCompensation = status

    # ---------------------------------------------------------------- real time commands

    def cancelJog(self):
        try:
            self._write(b'\x85')
        except GrblConnectionError:
            pass
