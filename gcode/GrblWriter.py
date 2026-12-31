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
import math
import re
import threading
import time
from bisect import bisect_right

from PySide6.QtCore import QObject, Signal

import pycnc_config
from gcode.GCodeAnalyzer import GCodeAnalyzer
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


class BacklashResult:
    """up: the measurements (mm) when Z changes from down to up, down: from up to down"""

    def __init__(self, up, down):
        self.up = up
        self.down = down

    @property
    def average(self):
        values = self.up + self.down
        return sum(values) / len(values)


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
                self.load_config(grblLine)
                self.analyzer.Reset()
                self.analyzer.fastf = self.g0_feed
                self.sync_position()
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
        oldMachineCoords = self.analyzer.getMachineXYZ()
        oldWorkCoords = self.analyzer.getWorkXYZ()

        self._check_homing(self.do_command("$H"))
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
                    self.sync_position()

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
                        self.do_command("G10 P0 L20 X%.4f Y%.4f Z%.4f" % (self.analyzer.x, self.analyzer.y, self.analyzer.z))
                        break
                    continue

                if line.startswith('<') and until is not None:
                    continue  # a status report requested by somebody else: not our response

                result.append(line)
                if line == until or until is None:
                    break

        return '\n'.join(result)

    def _send_other_codes(self):
        # sends the non-movement codes of a gcode line whose movement is going to be rewritten
        other = self.analyzer.lastNonMovementCodes.strip()
        if other:
            self._write(other + '\n')
            self.read_response()

    def do_compensated_move(self, lastMoveCommand):
        response = ""
        self._send_other_codes()
        if lastMoveCommand.isArc():  # arcs don't have a z movement: add one in the end
            lastMoveCommand.z += self.zCompensation.getZValue(lastMoveCommand.x, lastMoveCommand.y)
            self._write(lastMoveCommand.getCommand() + '\n')
            self.read_response()  # wait for previous command to be acknowledged
            self._write("G1 Z%.4f\n" % lastMoveCommand.z)
            response = self.read_response()
        else:
            for splitted_cmd in lastMoveCommand.splitMovement(self.zCompensation.spacing):
                splitted_cmd.z += self.zCompensation.getZValue(splitted_cmd.x, splitted_cmd.y)
                self._write(splitted_cmd.getCommand() + '\n')
                response = self.read_response()
        return response

    def _useZCompensation(self, lastMoveCommand):
        return (self.doZCompensation and
                self.zCompensation is not None and
                not self.analyzer.relative and  # z compensation only works in absolute coords
                self.analyzer.metric and  # ... and in metric units
                lastMoveCommand is not None)

    def do_command(self, gcode, wait=False, initCommand=False):
        """
            send the command to grbl, read the response and return it.
            if wait=True, wait for the stepper motion to complete before returning.
        """
        command = suppressAllInvalidGCodes(gcode.strip())
        if not command or command[0] == '(':
            return ""

        with self._lock:
            self.analyzer.Analyze(command)
            lastMoveCommand = self.analyzer.lastMovementGCode

            if self._useZCompensation(lastMoveCommand):
                response = self.do_compensated_move(lastMoveCommand)
            else:  # business as usual
                self._write(command + '\n')
                response = self.read_response(ignoreInitialize=initCommand)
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
            self.analyzer.Analyze(command)

            lastMoveCommand = self.analyzer.lastMovementGCode

            if self._useZCompensation(lastMoveCommand):
                # the do_compensated_move is blocking because it has to execute multiple commands.
                self.do_compensated_move(lastMoveCommand)
            else:  # business as usual
                self.waitAck += 1
                self._write(command + '\n')
        self.position_updated.emit(self.analyzer.getPosition())

    def ack_received(self):
        """Polls for the acknowledgement of the commands sent with do_command_nonblock. Never blocks.
        Returns (ack, line): ack is True when no more commands are waiting for an acknowledgement."""
        with self._lock:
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
            self.doZCompensation = False
            try:
                self.do_command("G90")  # absolute positioning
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
            self.doZCompensation = False
            try:
                zCompensation = ZCompensation(xRange, yRange, spacing)
                self.do_command("G90")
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
            self.doZCompensation = False
            try:
                self.do_command("G90")
                self.do_command("G21")
                self.wait_motion()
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

    def compensate_z(self, status=True):
        self.doZCompensation = status

    # ---------------------------------------------------------------- real time commands

    def cancelJog(self):
        try:
            self._write(b'\x85')
        except GrblConnectionError:
            pass
