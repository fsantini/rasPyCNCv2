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
A protocol-level emulator of a Grbl CNC controller (versions 1.1 and 0.9), without any GUI dependency.

It reproduces what a gcode sender can observe: welcome message, ok/error responses, real time commands
('?', '!', '~', soft reset, jog cancel), status reports in both formats, settings, check mode, jogging, homing,
probing against a simulated surface, alarms and the planner buffer. Motion is simulated in (scaled) real time at
constant speed (no acceleration), so moves take time and the machine state goes Idle -> Run/Jog -> Idle.

Usage:
    emu = GrblEmulator(version='1.1')
    emu.set_output(callback)       # callback(bytes) receives everything Grbl sends
    emu.start()                    # starts the simulation thread
    emu.receive(b'G0 X10\n')       # bytes sent by the host
"""

import math
import re
import threading
import time
from collections import deque

PLANNER_SIZE = 15
LINE_BUFFER_SIZE = 80
JOG_DECEL_TIME = 0.05  # s (machine time) the machine stays in the Jog state after a jog cancel
# Working area (mm): X and Y as in the Grbl settings of a Shapeoko 2. Its Z travel is only about 54 mm: here there are
# 60 mm above the default surface of the emulator window, and 10 mm below it
DEFAULT_TRAVEL = (290.0, 290.0, 70.0)
DEFAULT_SURFACE_Z = -60.0
# Where the tool is when the emulator starts with homing (homed machine coordinates: the limit switches are at 0)
HOMING_START = (-120.0, -80.0, -5.0)
HOMING_CYCLES = ((2,), (0, 1))  # as in Grbl: first Z, then X and Y together

ERRORS_09 = {
    1: "Expected command letter",
    2: "Bad number format",
    3: "Invalid statement",
    4: "Value < 0",
    5: "Setting disabled",
    8: "Busy or queued",
    9: "Alarm lock",
    11: "Line overflow",
    13: "Check Door",
    20: "Unsupported command",
    21: "Modal group violation",
    22: "Undefined feed rate",
    26: "Invalid gcode ID:26",
    33: "Invalid gcode ID:33",
}

ALARMS_09 = {
    1: "Hard/soft limit",
    3: "Abort during cycle",
    4: "Probe fail",
    5: "Probe fail",
    6: "Abort during cycle",
}

DEFAULT_SETTINGS = {
    0: 10, 1: 25, 2: 0, 3: 0, 4: 0, 5: 0, 6: 0, 10: 1, 11: 0.010, 12: 0.002, 13: 0,
    20: 0, 21: 0, 22: 0, 23: 0, 24: 25.0, 25: 500.0, 26: 250, 27: 1.0, 30: 1000, 31: 0, 32: 0,
    100: 250.0, 101: 250.0, 102: 250.0, 110: 5000.0, 111: 5000.0, 112: 1000.0,
    120: 100.0, 121: 100.0, 122: 50.0, 130: DEFAULT_TRAVEL[0], 131: DEFAULT_TRAVEL[1], 132: DEFAULT_TRAVEL[2],
}

SUPPORTED_G = {0, 1, 2, 3, 4, 10, 17, 18, 19, 20, 21, 28, 28.1, 30, 30.1, 38.2, 38.3, 38.4, 38.5, 40, 43.1, 49,
               53, 54, 55, 56, 57, 58, 59, 61, 80, 90, 91, 91.1, 92, 92.1, 93, 94}
SUPPORTED_M = {0, 1, 2, 3, 4, 5, 7, 8, 9, 30}
MOTION_G = {0, 1, 2, 3, 38.2, 38.3, 38.4, 38.5, 80}
WCS_NAMES = ['G54', 'G55', 'G56', 'G57', 'G58', 'G59']

_wordRe = re.compile(r'([A-Z])([-+]?[0-9]*\.?[0-9]*)')


class GrblError(Exception):
    def __init__(self, code):
        Exception.__init__(self, "error %d" % code)
        self.code = code


class Block:
    """A planner block: a polyline (straight move or interpolated arc), a dwell, a probe or a homing cycle"""

    def __init__(self, kind, points=None, feed=0.0, duration=0.0, motion=None, line=None):
        self.kind = kind  # 'move', 'jog', 'dwell', 'probe', 'home'
        self.points = points or []
        self.feed = feed  # mm/min
        self.duration = duration
        self.elapsed = 0.0
        self.motion = motion  # 0, 1, 2, 3 for moves
        self.line = line
        self.on_done = None
        self.segment = 0
        self.segmentDone = 0.0
        self.probeMode = None
        self.probeStarted = False
        self.probeRefused = False  # the probe was already in the final state
        self.phases = deque()  # homing: ({axis: target}, {axis: feed}) or the seconds of a pause

    @property
    def target(self):
        return self.points[-1] if self.points else None


class GrblEmulator:

    def __init__(self, version='1.1', homing=False, time_scale=1.0, report_wco=True, probe_surface=None,
                 travel=DEFAULT_TRAVEL, start=None):
        self.version = version
        self.time_scale = time_scale
        self.report_wco = report_wco
        # probe surface: function (x, y) -> z in machine coordinates. Default: a flat surface at machine Z=-10
        self.probe_surface = probe_surface or (lambda x, y: -10.0)
        self.z_backlash = 0.0  # mm that the motor turns without moving the tool, each time Z changes direction
        self._zSlack = 0.0  # tool Z - motor Z: 0 while going down, -z_backlash while going up
        self.settings = dict(DEFAULT_SETTINGS)
        self.settings[22] = 1 if homing else 0
        self.settings.update({130 + i: float(t) for i, t in enumerate(travel)})
        if version != '1.1':
            self.settings[10] = 3  # 0.9 reports both positions
        self.wcs = {name: [0.0, 0.0, 0.0] for name in WCS_NAMES}
        self.g28 = [0.0, 0.0, 0.0]
        self.g30 = [0.0, 0.0, 0.0]
        self.prb = [0.0, 0.0, 0.0]
        self.prbOk = 0
        self.mpos = [0.0, 0.0, 0.0]
        # Grbl doesn't know where the tool is when it starts: it reports 0 until the homing cycle. The physical position
        # is mpos + frame. The frame is 0 after homing. `start` is the physical position at the beginning
        self.frame = list(start or (HOMING_START if homing else (0.0, 0.0, 0.0)))
        self.estop = False  # the emergency stop button is pressed

        self._lock = threading.RLock()
        self._output = None
        self._thread = None
        self._quit = threading.Event()

        # observers (for the GUI): called with (direction, line), direction is 'rx' or 'tx'
        self.line_listeners = []
        self.toolpath = []  # (x0, y0, z0, x1, y1, z1, motion), physical position
        self._toolpathBase = 0
        self.toolpathEpoch = 0
        self.injectErrorNext = None
        self.linesReceived = 0
        self.statusRequests = 0

        self._powerUp()

    # ------------------------------------------------------------------ public interface

    def set_output(self, callback):
        with self._lock:
            self._output = callback

    def start(self):
        if self._thread is None:
            self._quit.clear()
            self._thread = threading.Thread(target=self._simulationLoop, name="GrblEmulator", daemon=True)
            self._thread.start()

    def stop(self):
        self._quit.set()
        if self._thread is not None:
            self._thread.join(2)
            self._thread = None

    def receive(self, data):
        """Bytes sent by the host to Grbl"""
        with self._lock:
            for byte in data:
                self._receiveByte(byte)
            self._serviceInput()

    def tick(self, dt):
        """Advances the simulation by dt seconds of real time (scaled by time_scale)"""
        with self._lock:
            self._advance(dt * self.time_scale)
            self._serviceInput()

    def power_cycle(self):
        with self._lock:
            self._powerUp()

    def soft_reset(self):
        with self._lock:
            self._softReset()

    def trigger_alarm(self, code=1):
        """Simulates e.g. a hard limit switch being hit"""
        with self._lock:
            self.planner.clear()
            self.planPos = list(self.mpos)
            self._raiseAlarm(code)

    def emergency_stop(self, pressed):
        """The emergency stop button of the machine, wired to the reset and safety door inputs of Grbl: when it is
        pressed everything stops, and Grbl cannot be unlocked or homed until the button is released"""
        with self._lock:
            if pressed == self.estop:
                return
            self.estop = pressed
            if pressed:
                homing = self.planner and self.planner[0].kind == 'home'
                self.planner.clear()
                self.jogDecel = 0.0
                self._raiseAlarm(6 if homing else 3)
                self._softReset()

    def inject_error(self, code=20):
        """The next gcode line will be answered with error:code"""
        with self._lock:
            self.injectErrorNext = code

    def feed_hold(self):
        with self._lock:
            self._realtime(ord('!'))

    def cycle_start(self):
        with self._lock:
            self._realtime(ord('~'))

    TOOLPATH_MAX = 200000

    def toolpath_segments(self, since=0):
        """Returns (segments added since the index `since`, new index, epoch). The epoch changes when the toolpath
        is cleared: then the caller must start again from 0"""
        with self._lock:
            start = max(since, self._toolpathBase) - self._toolpathBase
            return self.toolpath[start:], self._toolpathBase + len(self.toolpath), self.toolpathEpoch

    def clear_toolpath(self):
        with self._lock:
            self.toolpath = []
            self._toolpathBase = 0
            self.toolpathEpoch += 1

    def snapshot(self):
        with self._lock:
            tool = self._tool(self.mpos)
            wcs = self.wcs[self.modal['wcs']]
            head = [t - f for t, f in zip(tool, self.frame)]
            return {
                'state': self._stateName(),
                'mpos': tuple(self.mpos),
                'wpos': tuple(self._workPos(self.mpos)),
                'wco': tuple(self._workOffset()),
                # where the head really is, with the backlash, in machine and in work coordinates. The tool length offset
                # is not included, because rasPyCNC uses it for the backlash compensation
                'head': tuple(head),
                'headWork': tuple(h - w - g for h, w, g in zip(head, wcs, self.g92)),
                'surface': tool[2] - self.probe_surface(tool[0], tool[1]),  # height above the probe surface
                'tool': tuple(tool),  # physical positions, for drawing
                'origin': tuple(self._physical(self._workOffset())),
                'feed': self.planner[0].feed if self.planner and self.planner[0].kind != 'dwell' else 0.0,
                'spindle': self.spindle,
                'planner': len(self.planner),
                'lines': self.linesReceived,
                'checkMode': self.checkMode,
                'version': self.version,
                'homing': self.settings.get(22, 0) == 1,
                'estop': self.estop,
                'limits': self.settings.get(21, 0) == 1,
                'travel': tuple(self.settings[130 + i] for i in range(3)),  # the switches are at -travel and 0
            }

    # ------------------------------------------------------------------ state

    def _powerUp(self):
        self.alarm = False
        self.alarmCode = None
        # the tool stays where it is, but Grbl forgets the position
        self.frame = self._physical(self.mpos)
        self.mpos = [0.0, 0.0, 0.0]
        self._resetVolatile()
        self._welcome()
        if self.settings.get(22, 0) == 1 or self.estop:
            self.alarm = True
            self._send("[MSG:'$H'|'$X' to unlock]" if self.version == '1.1' else "['$H'|'$X' to unlock]")

    def _resetVolatile(self):
        self.planner = deque()
        self.planPos = list(self.mpos)
        self.rxLine = bytearray()
        self.rxQueue = deque()
        self.waiting = None  # block whose completion the input processing is waiting for
        self.hold = False
        self.jogDecel = 0.0
        self.checkMode = False
        self.g92 = [0.0, 0.0, 0.0]
        self.tlo = 0.0
        self.modal = {'motion': 0, 'wcs': 'G54', 'plane': 17, 'units': 21, 'distance': 90, 'feedmode': 94}
        self.feed = 0.0
        self.spindle = 'M5'
        self.spindleSpeed = 0.0
        self.coolant = 'M9'
        self.tool = 0

    def _welcome(self):
        if self.version == '1.1':
            self._send("")
            self._send("Grbl 1.1h ['$' for help]")
        else:
            self._send("")
            self._send("Grbl 0.9j ['$' for help]")

    def _softReset(self):
        moving = bool(self.planner) and not self.hold or self.jogDecel > 0
        if moving:
            self._raiseAlarm(6 if self.planner and self.planner[0].kind == 'home' else 3, report=True)
        wasAlarm = self.alarm
        self._resetVolatile()
        self.alarm = wasAlarm
        self._welcome()
        if self.alarm:
            self._send("[MSG:'$H'|'$X' to unlock]" if self.version == '1.1' else "['$H'|'$X' to unlock]")

    def _raiseAlarm(self, code, report=True):
        self.alarm = True
        self.alarmCode = code
        if report:
            if self.version == '1.1':
                self._send("ALARM:%d" % code)
            else:
                self._send("ALARM: %s" % ALARMS_09.get(code, "Alarm"))

    def _stateName(self):
        if self.alarm:
            return 'Alarm'
        if self.planner and self.planner[0].kind == 'home':
            return 'Home'
        if self.hold:
            return 'Hold:0' if self.version == '1.1' else 'Hold'
        if self.checkMode:
            return 'Check'
        if self.planner:
            if self.planner[0].kind == 'jog':
                return 'Jog'
            return 'Run'
        if self.jogDecel > 0:
            return 'Jog'
        return 'Idle'

    def _physical(self, mpos):
        return [m + f for m, f in zip(mpos, self.frame)]

    def _slackAt(self, mpos):
        """The slack after a move from the current position, without changes of direction"""
        return min(0.0, max(-self.z_backlash, self._zSlack - (mpos[2] - self.mpos[2])))

    def _tool(self, mpos):
        """Where the tool really is after a move to mpos"""
        x, y, z = self._physical(mpos)
        return [x, y, z + self._slackAt(mpos)]

    def _workOffset(self):
        wcs = self.wcs[self.modal['wcs']]
        return [wcs[0] + self.g92[0], wcs[1] + self.g92[1], wcs[2] + self.g92[2] + self.tlo]

    def _workPos(self, mpos):
        off = self._workOffset()
        return [m - o for m, o in zip(mpos, off)]

    # ------------------------------------------------------------------ output

    def _send(self, line):
        for listener in self.line_listeners:
            try:
                listener('tx', line)
            except Exception:
                pass
        if self._output is not None:
            try:
                self._output((line + "\r\n").encode('ascii', errors='replace'))
            except Exception:
                pass

    def _sendError(self, code):
        if self.version == '1.1':
            self._send("error:%d" % code)
        else:
            self._send("error: %s" % ERRORS_09.get(code, "Invalid gcode ID:%d" % code))

    def _fmt(self, v):
        return ','.join("%.3f" % c for c in v)

    def _statusReport(self):
        self.statusRequests += 1
        state = self._stateName()
        feed = self.planner[0].feed if self.planner and self.planner[0].kind in ('move', 'jog', 'probe') else 0.0
        wpos = self._workPos(self.mpos)
        if self.version == '1.1':
            if int(self.settings.get(10, 1)) & 1:
                pos = "MPos:" + self._fmt(self.mpos)
            else:
                pos = "WPos:" + self._fmt(wpos)
            report = "<%s|%s|FS:%d,%d" % (state, pos, feed, self.spindleSpeed if self.spindle != 'M5' else 0)
            if self.report_wco:
                report += "|WCO:" + self._fmt(self._workOffset())
            report += ">"
        else:
            report = "<%s,MPos:%s,WPos:%s>" % (state, self._fmt(self.mpos), self._fmt(wpos))
        self._send(report)

    # ------------------------------------------------------------------ input

    def _receiveByte(self, byte):
        if self._realtime(byte):
            return
        if byte == ord('\n') or byte == ord('\r'):
            if self.rxLine:
                line = self.rxLine.decode('latin-1')
                self.rxLine = bytearray()
                self.rxQueue.append(line)
                self.linesReceived += 1
                for listener in self.line_listeners:
                    try:
                        listener('rx', line)
                    except Exception:
                        pass
            return
        if len(self.rxLine) > 255:
            return
        self.rxLine.append(byte)

    def _realtime(self, byte):
        """Handles real time commands. Returns True if the byte was a real time command"""
        if byte == ord('?'):
            self._statusReport()
            return True
        if byte == ord('!'):
            if self.planner and not self.alarm:
                self.hold = True
            return True
        if byte == ord('~'):
            self.hold = False
            return True
        if byte == 0x18:
            self._softReset()
            return True
        if self.version == '1.1':
            if byte == 0x85:  # jog cancel
                if self.planner and all(b.kind == 'jog' for b in self.planner):
                    self.planner.clear()
                    self.planPos = list(self.mpos)
                    self.jogDecel = JOG_DECEL_TIME
                return True
            if byte >= 0x80:
                return True  # other 1.1 real time commands (overrides, safety door) are ignored
        return False  # Grbl 0.9 puts any other byte in the line buffer

    def _serviceInput(self):
        while self.rxQueue and self.waiting is None:
            line = self.rxQueue[0]
            try:
                result = self._executeLine(line)
            except GrblError as e:
                self._popLine(line)
                self._sendError(e.code)
                continue
            if result == 'wait':
                return  # retry when the planner has space/has finished
            self._popLine(line)
            if result == 'ok':
                self._send("ok")
            # 'deferred': the ok is sent when the block completes

    def _popLine(self, line):
        # the line may already be gone if it caused a reset
        if self.rxQueue and self.rxQueue[0] is line:
            self.rxQueue.popleft()

    # ------------------------------------------------------------------ line execution

    def _executeLine(self, rawLine):
        if len(rawLine) > LINE_BUFFER_SIZE:
            raise GrblError(11)

        # remove comments and spaces, uppercase
        line = re.sub(r'\([^)]*\)', '', rawLine)
        line = line.split(';')[0]
        line = re.sub(r'[\x00-\x20]', '', line).upper()
        if not line:
            return 'ok'

        if line.startswith('$'):
            return self._systemCommand(line)

        if self.alarm:
            raise GrblError(9)
        if self.version == '1.1' and self._stateName() == 'Jog':
            raise GrblError(9)  # gcode is locked out during jog

        if self.injectErrorNext is not None:
            code = self.injectErrorNext
            self.injectErrorNext = None
            raise GrblError(code)

        return self._gcodeLine(line)

    def _systemCommand(self, line):
        if line == '$':
            self._send("[HLP:$$ $# $G $I $N $x=val $Nx=line $J=line $SLP $C $X $H ~ ! ? ctrl-x]" if self.version == '1.1'
                       else "$$ (view Grbl settings)")
            return 'ok'
        if line == '$$':
            for key in sorted(self.settings):
                value = self.settings[key]
                if isinstance(value, float) and not value.is_integer() or key in (11, 12, 24, 25, 27, 100, 101, 102, 110, 111, 112, 120, 121, 122, 130, 131, 132):
                    text = "$%d=%.3f" % (key, value)
                else:
                    text = "$%d=%d" % (key, value)
                if self.version != '1.1':
                    text += " (setting)"
                self._send(text)
            return 'ok'
        if line == '$#':
            for name in WCS_NAMES:
                self._send("[%s:%s]" % (name, self._fmt(self.wcs[name])))
            self._send("[G28:%s]" % self._fmt(self.g28))
            self._send("[G30:%s]" % self._fmt(self.g30))
            self._send("[G92:%s]" % self._fmt(self.g92))
            self._send("[TLO:%.3f]" % self.tlo)
            self._send("[PRB:%s:%d]" % (self._fmt(self.prb), self.prbOk))
            return 'ok'
        if line == '$G':
            m = self.modal
            words = "G%d %s G%d G%d G%d G%d %s %s T%d F%d S%d" % (
                m['motion'] if m['motion'] in (0, 1, 2, 3) else 80, m['wcs'], m['plane'], m['units'], m['distance'],
                m['feedmode'], self.spindle, self.coolant, self.tool, self.feed, self.spindleSpeed)
            self._send("[GC:%s]" % words if self.version == '1.1' else "[%s]" % words)
            return 'ok'
        if line == '$I':
            self._send("[VER:1.1h.20190825:]" if self.version == '1.1' else "[0.9j.20160303:]")
            if self.version == '1.1':
                self._send("[OPT:V,15,128]")
            return 'ok'
        if line == '$X':
            if self.estop:
                raise GrblError(13)
            if self.alarm:
                self.alarm = False
                self.alarmCode = None
                self._send("[MSG:Caution: Unlocked]" if self.version == '1.1' else "[Caution: Unlocked]")
            return 'ok'
        if line == '$H':
            if self.settings.get(22, 0) != 1:
                raise GrblError(5)
            if self.estop:
                raise GrblError(13)
            if self.planner:
                return 'wait'
            block = Block('home')
            block.phases = self._homingPhases()

            def homed():
                self.alarm = False
                self.mpos = self._physical(self.mpos)  # now Grbl knows the position
                self.frame = [0.0, 0.0, 0.0]
                self.planPos = list(self.mpos)
                self._send("ok")
            block.on_done = homed
            self.planner.append(block)
            self.alarm = False  # homing is allowed in alarm state
            self.waiting = block
            return 'deferred'
        if line == '$C':
            if self.checkMode:
                self._send("[MSG:Disabled]" if self.version == '1.1' else "[Disabled]")
                self._send("ok")
                self._softReset()
                return 'done'
            if self.alarm or self.planner:
                raise GrblError(8)
            self.checkMode = True
            self._send("[MSG:Enabled]" if self.version == '1.1' else "[Enabled]")
            return 'ok'
        if line.startswith('$J='):
            if self.version != '1.1':
                raise GrblError(3)
            if self.alarm or self._stateName() not in ('Idle', 'Jog'):
                raise GrblError(8)
            return self._jog(line[3:])
        m = re.match(r'^\$([0-9]+)=([-0-9.]+)$', line)
        if m:
            if self.planner:
                raise GrblError(8)
            self.settings[int(m.group(1))] = float(m.group(2))
            return 'ok'
        if line.startswith('$N') or line == '$SLP':
            return 'ok'
        raise GrblError(3)

    @staticmethod
    def _parseWords(line):
        words = []
        pos = 0
        while pos < len(line):
            m = _wordRe.match(line, pos)
            if m is None:
                raise GrblError(1)
            letter, number = m.group(1), m.group(2)
            if number in ('', '.', '-', '+', '-.', '+.'):
                raise GrblError(2)
            words.append((letter, float(number)))
            pos = m.end()
        return words

    def _jog(self, text):
        words = self._parseWords(text)
        relative = False
        machine = False
        inches = self.modal['units'] == 20
        axes = {}
        feed = None
        for letter, value in words:
            if letter == 'G':
                if value == 91:
                    relative = True
                elif value == 90:
                    relative = False
                elif value == 20:
                    inches = True
                elif value == 21:
                    inches = False
                elif value == 53:
                    machine = True
                else:
                    raise GrblError(16)
            elif letter in 'XYZ':
                axes[letter] = value
            elif letter == 'F':
                feed = value
            else:
                raise GrblError(16)
        if feed is None:
            raise GrblError(22)
        if not axes:
            raise GrblError(26)
        target = self._target(axes, relative, inches, machine)
        conv = 25.4 if inches else 1.0
        self._planMove(target, feed * conv, kind='jog', motion=1)
        return 'ok'

    def _target(self, axes, relative, inches, machine):
        conv = 25.4 if inches else 1.0
        target = list(self.planPos)
        off = self._workOffset()
        for i, letter in enumerate('XYZ'):
            if letter in axes:
                v = axes[letter] * conv
                if relative:
                    target[i] = self.planPos[i] + v
                elif machine:
                    target[i] = v
                else:
                    target[i] = v + off[i]
        return target

    def _planMove(self, target, feed, kind='move', motion=1, points=None, line=None):
        if points is None:
            points = [list(self.planPos), list(target)]
        maxRate = self.settings.get(110, 5000.0)
        if all(abs(points[0][i] - target[i]) < 1e-9 for i in (0, 1)):
            maxRate = self.settings.get(112, 1000.0)  # Z only
        speed = maxRate if motion == 0 else min(feed, maxRate)
        block = Block(kind, points=points, feed=speed, motion=motion, line=line)
        self.planner.append(block)
        self.planPos = list(target)
        return block

    def _arcPoints(self, start, target, center, clockwise):
        radius = math.hypot(start[0] - center[0], start[1] - center[1])
        a0 = math.atan2(start[1] - center[1], start[0] - center[0])
        a1 = math.atan2(target[1] - center[1], target[0] - center[0])
        if clockwise:
            sweep = a0 - a1
            if sweep <= 1e-9:
                sweep += 2 * math.pi
            sweep = -sweep
        else:
            sweep = a1 - a0
            if sweep <= 1e-9:
                sweep += 2 * math.pi
        n = max(2, int(abs(sweep) * radius / 0.5), int(abs(sweep) / (math.pi / 36)))
        points = []
        for k in range(n + 1):
            t = k / float(n)
            a = a0 + sweep * t
            points.append([center[0] + radius * math.cos(a), center[1] + radius * math.sin(a),
                           start[2] + (target[2] - start[2]) * t])
        points[-1] = list(target)
        return points

    def _gcodeLine(self, line):
        words = self._parseWords(line)
        gcodes = [v for (l, v) in words if l == 'G']
        mcodes = [v for (l, v) in words if l == 'M']
        values = {}
        for letter, value in words:
            if letter in 'GMN':
                continue
            if letter in values:
                raise GrblError(25)  # repeated word
            values[letter] = value

        for g in gcodes:
            if round(g, 1) not in SUPPORTED_G:
                raise GrblError(20)
        for m in mcodes:
            if m not in SUPPORTED_M:
                raise GrblError(20)
        if len([g for g in gcodes if round(g, 1) in MOTION_G]) > 1:
            raise GrblError(21)
        if len([m for m in mcodes if m in (3, 4, 5)]) > 1:
            raise GrblError(21)

        gset = set(round(g, 1) for g in gcodes)
        nonModal = gset & {4, 10, 28, 28.1, 30, 30.1, 53, 92, 92.1}
        syncNeeded = bool(nonModal & {4, 10, 28, 30, 92, 92.1}) or (gset & {38.2, 38.3, 38.4, 38.5}) or \
            bool(set(mcodes) & {0, 1, 2, 3, 4, 5, 7, 8, 9, 30})
        motion = None
        for g in gcodes:
            if round(g, 1) in MOTION_G:
                motion = round(g, 1)
        axesWords = {k: v for k, v in values.items() if k in 'XYZ'}
        if motion is None and axesWords and not (nonModal & {10, 28, 30, 92}):
            motion = self.modal['motion']
        isMotion = motion is not None and motion != 80 and bool(axesWords) and not (nonModal & {10, 28, 30, 92})
        if isMotion and len(self.planner) >= PLANNER_SIZE:
            return 'wait'
        if syncNeeded and (self.planner or self.jogDecel > 0) and not self.checkMode:
            return 'wait'

        # ---- modal state changes (executed before motion, like Grbl)
        newModal = dict(self.modal)
        for g in gset:
            if g in (17, 18, 19):
                newModal['plane'] = int(g)
            elif g in (20, 21):
                newModal['units'] = int(g)
            elif g in (90, 91):
                newModal['distance'] = int(g)
            elif g in (93, 94):
                newModal['feedmode'] = int(g)
            elif g in (54, 55, 56, 57, 58, 59):
                newModal['wcs'] = 'G%d' % int(g)
        inches = newModal['units'] == 20
        conv = 25.4 if inches else 1.0
        relative = newModal['distance'] == 91

        if 'F' in values:
            if values['F'] < 0:
                raise GrblError(4)
            newFeed = values['F'] * conv
        else:
            newFeed = self.feed
        if isMotion and motion in (1, 2, 3, 38.2, 38.3, 38.4, 38.5) and newFeed <= 0:
            raise GrblError(22)
        if isMotion and motion in (2, 3) and not any(k in values for k in 'IJR'):
            raise GrblError(26)
        if 4 in gset and 'P' not in values:
            raise GrblError(28)
        if 10 in gset and ('L' not in values or values['L'] not in (2, 20)):
            raise GrblError(28)

        if self.checkMode:
            self.modal = newModal
            self.feed = newFeed
            if motion is not None and motion != 80:
                self.modal['motion'] = motion
            return 'ok'

        self.modal = newModal
        self.feed = newFeed
        if 'S' in values:
            self.spindleSpeed = values['S']
        if 'T' in values:
            self.tool = int(values['T'])
        for m in mcodes:
            if m in (3, 4, 5):
                self.spindle = 'M%d' % int(m)
            elif m in (7, 8, 9):
                self.coolant = 'M%d' % int(m)
            elif m in (2, 30):
                self.modal.update({'motion': 1, 'wcs': 'G54', 'plane': 17, 'distance': 90, 'feedmode': 94})
                self.spindle = 'M5'
                self.coolant = 'M9'
            elif m in (0, 1):
                self.hold = True

        # ---- non modal commands
        if 4 in gset:
            block = Block('dwell', duration=max(0.0, values['P']))
            self.planner.append(block)

            def dwellDone():
                self._send("ok")
            block.on_done = dwellDone
            self.waiting = block
            return 'deferred'

        if 10 in gset:
            p = int(values.get('P', 0))
            if p < 0 or p > 6:
                raise GrblError(29)
            name = self.modal['wcs'] if p == 0 else WCS_NAMES[p - 1]
            for i, letter in enumerate('XYZ'):
                if letter in values:
                    if values['L'] == 20:
                        # current position becomes the given work coordinate
                        self.wcs[name][i] = self.planPos[i] - values[letter] * conv - self.g92[i] - (self.tlo if i == 2 else 0)
                    else:
                        self.wcs[name][i] = values[letter] * conv
            return 'ok'

        if 92 in gset:
            wcs = self.wcs[self.modal['wcs']]
            for i, letter in enumerate('XYZ'):
                if letter in values:
                    self.g92[i] = self.planPos[i] - wcs[i] - values[letter] * conv - (self.tlo if i == 2 else 0)
            return 'ok'
        if 92.1 in gset:
            self.g92 = [0.0, 0.0, 0.0]
            return 'ok'
        if 28.1 in gset:
            self.g28 = list(self.planPos)
            return 'ok'
        if 30.1 in gset:
            self.g30 = list(self.planPos)
            return 'ok'
        if 28 in gset or 30 in gset:
            stored = self.g28 if 28 in gset else self.g30
            if axesWords:
                via = self._target(axesWords, relative, inches, False)
                self._planMove(via, 0, motion=0)
            self._planMove(list(stored), 0, motion=0)
            return 'ok'
        if 43.1 in gset or 49 in gset:  # explicit axis commands: the Z word is not a movement
            if gset & {0, 1, 2, 3, 38.2, 38.3, 38.4, 38.5}:
                raise GrblError(24)
            if 49 in gset:
                self.tlo = 0.0
            elif 'Z' in values:
                self.tlo = values['Z'] * conv
            return 'ok'

        # ---- motion
        if motion is not None and motion != 80:
            self.modal['motion'] = motion
        if not isMotion:
            return 'ok'

        machine = 53 in gset
        target = self._target(axesWords, relative and not machine, inches, machine)

        if motion in (38.2, 38.3, 38.4, 38.5):
            block = self._planMove(target, newFeed, kind='probe', motion=1, line=line)
            block.probeMode = motion

            def probeDone():
                if block.probeRefused:
                    self._raiseAlarm(4)
                    self._send("ok")
                    return
                self.prb = list(self.mpos)
                if block.probeTouched:
                    self.prbOk = 1
                    self._send("[PRB:%s:1]" % self._fmt(self.prb))
                    self._send("ok")
                else:
                    self.prbOk = 0
                    self._send("[PRB:%s:0]" % self._fmt(self.prb))
                    if motion in (38.2, 38.4):
                        self._raiseAlarm(5 if self.version == '1.1' else 4)
                    self._send("ok")
            block.probeTouched = False
            block.on_done = probeDone
            self.waiting = block
            return 'deferred'

        if motion in (2, 3):
            start = self.planPos
            if 'R' in values:
                center = self._centerFromRadius(start, target, values['R'] * conv, motion == 2)
            else:
                center = [start[0] + values.get('I', 0.0) * conv, start[1] + values.get('J', 0.0) * conv]
            points = self._arcPoints(start, target, center, motion == 2)
            self._planMove(target, newFeed, motion=int(motion), points=points, line=line)
        else:
            self._planMove(target, newFeed, motion=int(motion), line=line)
        return 'ok'

    @staticmethod
    def _centerFromRadius(start, target, r, clockwise):
        dx = target[0] - start[0]
        dy = target[1] - start[1]
        d = math.hypot(dx, dy)
        if d == 0 or abs(r) < d / 2:
            raise GrblError(33)
        h = math.sqrt(max(0.0, r * r - (d / 2) ** 2))
        mx = start[0] + dx / 2
        my = start[1] + dy / 2
        sign = -1 if clockwise else 1
        if r < 0:
            sign = -sign
        return [mx - sign * h * dy / d, my + sign * h * dx / d]

    # ------------------------------------------------------------------ simulation

    def _simulationLoop(self):
        last = time.monotonic()
        while not self._quit.is_set():
            time.sleep(0.005)
            now = time.monotonic()
            self.tick(now - last)
            last = now

    def _advance(self, dt):
        if self.jogDecel > 0:
            self.jogDecel = max(0.0, self.jogDecel - dt)
        if self.alarm and not (self.planner and self.planner[0].kind == 'home'):
            return
        if self.hold:
            return
        while dt > 1e-12 and self.planner:
            block = self.planner[0]
            if block.kind == 'home':
                dt = self._advanceHoming(block, dt)
                continue
            if block.kind == 'dwell':
                remaining = block.duration - block.elapsed
                if dt >= remaining:
                    dt -= remaining
                    self._completeBlock()
                else:
                    block.elapsed += dt
                    dt = 0
                continue
            dt = self._advanceMove(block, dt)

    def _homingPhases(self):
        """The homing cycle of Grbl. For each group of axes: fast search of the switch ($25), pull-off ($27), slow
        approach to locate the switch precisely ($24), pull-off. After each move there is a pause ($26)."""
        s = self.settings
        locate, seek, pulloff = s[24], s[25], s[27]
        phases = deque()
        for axes in HOMING_CYCLES:
            switch, off = {}, {}
            for i in axes:
                negative = int(s[23]) & (1 << i)  # $23: the switch is at the negative end of the travel
                position = -s[130 + i] if negative else 0.0
                switch[i] = position - self.frame[i]
                off[i] = switch[i] + (pulloff if negative else -pulloff)
            for target, rate in ((switch, seek), (off, seek), (switch, locate), (off, seek)):
                phases.append((target, {i: max(1.0, min(rate, s[110 + i])) for i in axes}))
                phases.append(s[26] / 1000.0)
        return phases

    def _advanceHoming(self, block, dt):
        """Each axis moves at the homing rate and stops at its own switch. Returns the time left"""
        while block.phases and dt > 1e-12:
            phase = block.phases[0]
            if not isinstance(phase, tuple):  # pause
                if dt < phase:
                    block.phases[0] = phase - dt
                    return 0
                dt -= phase
                block.phases.popleft()
                continue
            target, rates = phase
            block.feed = max(rates.values())
            newPos = list(self.mpos)
            duration = 0.0
            for i, rate in rates.items():
                distance = target[i] - self.mpos[i]
                axisTime = abs(distance) / (rate / 60.0)
                duration = max(duration, axisTime)
                newPos[i] = target[i] if axisTime <= dt else self.mpos[i] + distance * dt / axisTime
            if duration > 0:
                self._move(newPos, block)
            if duration > dt:
                return 0
            dt -= duration
            block.phases.popleft()
        if not block.phases:
            self._completeBlock()
        return dt

    def _advanceMove(self, block, dt):
        speed = block.feed / 60.0  # mm/s
        if speed <= 0:
            speed = 1.0
        closing = block.probeMode in (38.2, 38.3)  # G38.4 and G38.5 stop when the probe opens
        if block.kind == 'probe' and not block.probeStarted:
            block.probeStarted = True
            if self._probeContact(self.mpos) == closing:  # nothing to wait for: Grbl refuses to move
                block.probeRefused = True
                self.planPos = list(self.mpos)
                self._completeBlock()
                return dt
        while dt > 1e-12 and block.segment < len(block.points) - 1:
            p0 = block.points[block.segment]
            p1 = block.points[block.segment + 1]
            seglen = math.sqrt(sum((b - a) ** 2 for a, b in zip(p0, p1)))
            remaining = seglen - block.segmentDone
            step = speed * dt
            if step >= remaining:
                newDone = seglen
                dt -= remaining / speed
            else:
                newDone = block.segmentDone + step
                dt = 0
            t = newDone / seglen if seglen > 0 else 1.0
            newPos = [a + (b - a) * t for a, b in zip(p0, p1)]
            if block.kind == 'probe' and self._probeContact(newPos) == closing:
                newPos = self._findContact(list(self.mpos), newPos, closing)
                self._move(newPos, block)
                block.probeTouched = True
                self.planPos = list(newPos)
                self._completeBlock()
                return dt
            limit = self._limitContact(self.mpos, newPos)
            if limit is not None:
                self._move(limit, block)
                self.trigger_alarm(1)
                return 0
            self._move(newPos, block)
            if newDone >= seglen:
                block.segment += 1
                block.segmentDone = 0.0
            else:
                block.segmentDone = newDone
        if block.segment >= len(block.points) - 1:
            self._completeBlock()
        return dt

    def _limitContact(self, a, b):
        """Hard limits ($21): there are switches at both ends of each axis. Returns the point where the move a-b hits
        one, or None. As in Grbl only the contact counts: a tool that is already on a switch can move away."""
        if self.settings.get(21, 0) != 1:
            return None
        first = None
        for i, (p, q) in enumerate(zip(self._tool(a), self._tool(b))):
            for position, sign in ((0.0, 1), (-self.settings[130 + i], -1)):
                before, after = (p - position) * sign, (q - position) * sign  # > 0: beyond the switch
                if before < -1e-6 and after >= 0:
                    t = before / (before - after)
                    first = t if first is None else min(first, t)
        if first is None:
            return None
        return [p + (q - p) * first for p, q in zip(a, b)]

    def _probeContact(self, pos):
        x, y, z = self._tool(pos)
        return z <= self.probe_surface(x, y)

    def _findContact(self, a, b, closed=True):
        """The point between a and b where the probe closes (or opens)"""
        for _ in range(40):
            mid = [(x + y) / 2 for x, y in zip(a, b)]
            if self._probeContact(mid) == closed:
                b = mid
            else:
                a = mid
        return b

    def _move(self, newPos, block):
        self.toolpath.append((*self._tool(self.mpos), *self._tool(newPos),
                              block.motion if block.kind == 'move' else block.kind))
        if len(self.toolpath) > self.TOOLPATH_MAX:
            drop = self.TOOLPATH_MAX // 4
            del self.toolpath[:drop]
            self._toolpathBase += drop
        self._zSlack = self._slackAt(newPos)
        self.mpos = list(newPos)

    def _completeBlock(self):
        block = self.planner.popleft()
        if block.on_done is not None:
            block.on_done()
        if self.waiting is block:
            self.waiting = None


class EmulatorTransport:
    """An in-process replacement of serial.Serial connected to a GrblEmulator (used by the --dummy mode and tests)"""

    def __init__(self, emulator, timeout=0.5):
        self.emulator = emulator
        self.timeout = timeout
        self._buffer = bytearray()
        self._cond = threading.Condition()
        self._closed = False
        emulator.set_output(self._onOutput)

    def _onOutput(self, data):
        with self._cond:
            self._buffer.extend(data)
            self._cond.notify_all()

    def write(self, data):
        if self._closed:
            raise IOError("Port closed")
        self.emulator.receive(bytes(data))
        return len(data)

    def readline(self):
        deadline = time.monotonic() + self.timeout
        with self._cond:
            while True:
                if self._closed:
                    raise IOError("Port closed")
                idx = self._buffer.find(b'\n')
                if idx >= 0:
                    line = bytes(self._buffer[:idx + 1])
                    del self._buffer[:idx + 1]
                    return line
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    line = bytes(self._buffer)
                    self._buffer.clear()
                    return line
                self._cond.wait(remaining)

    @property
    def in_waiting(self):
        with self._cond:
            return len(self._buffer)

    def reset_input_buffer(self):
        with self._cond:
            self._buffer.clear()

    def close(self):
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        self.emulator.set_output(None)
