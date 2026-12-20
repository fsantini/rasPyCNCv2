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

# Translates jog requests into Grbl commands. All the commands are executed in the TaskWorker thread, so
# the GUI never blocks. While a jog command is running, new move requests are discarded (the joggers send
# them continuously anyway), but stop/zero requests are always queued.

import math

from PySide6.QtCore import QObject, Signal

import pycnc_config


class JogHelper(QObject):
    """Jogging for Grbl 0.9 (normal G-code moves)"""

    error_event = Signal(object)

    def __init__(self, worker, grbl=None):
        QObject.__init__(self)
        self.worker = worker
        self.grblWriter = grbl

    def setGrbl(self, grbl):
        self.grblWriter = grbl

    def isBusy(self):
        return self.worker.is_busy()

    def _onError(self, e):
        self.error_event.emit(e)

    def run_task(self, fn, drop_if_busy=True):
        if self.grblWriter is None:
            return False
        return self.worker.submit(fn, on_error=self._onError, drop_if_busy=drop_if_busy)

    def run_command(self, cmd, cncWait=False, drop_if_busy=True):
        grbl = self.grblWriter

        def task():
            grbl.do_command(cmd, cncWait)
            grbl.update_position()

        return self.run_task(task, drop_if_busy)

    @staticmethod
    def _moveCommand(xyz, feed):
        if feed is None or feed < 0:
            return "G0 X%.3f Y%.3f Z%.3f" % (xyz[0], xyz[1], xyz[2])
        return "G1 X%.3f Y%.3f Z%.3f F%d" % (xyz[0], xyz[1], xyz[2], feed)

    def _move(self, xyz, feed, relative):
        grbl = self.grblWriter
        cmd = self._moveCommand(xyz, feed)

        def task():
            # the modal state is checked when the command is actually executed
            if relative and not grbl.analyzer.relative:
                grbl.do_command("G91")
            elif not relative and grbl.analyzer.relative:
                grbl.do_command("G90")
            if not grbl.analyzer.metric:
                grbl.do_command("G21")
            grbl.do_command(cmd, True)
            grbl.update_position()

        return self.run_task(task)

    def relative_move(self, xyz, feed=None):
        """Move by exactly xyz (mm). If feed is None, a G0 is executed"""
        return self._move(xyz, feed, True)

    def continuous_move(self, xyz, feed):
        """Called repeatedly while a joystick/wheel is held. With Grbl 0.9 this is a normal relative move"""
        if all(v == 0 for v in xyz):
            return self.stop_jog()
        return self._move(xyz, feed, True)

    def stop_jog(self):
        # Grbl 0.9 has no jog cancel: the moves are short and blocking
        return True

    def absolute_move(self, xyz, feed=None):
        return self._move(xyz, feed, False)

    def home_update(self, xyz):
        cmd = "G10 P0 L20"
        if xyz[0] is not None:
            cmd += " X%.3f" % xyz[0]
        if xyz[1] is not None:
            cmd += " Y%.3f" % xyz[1]
        if xyz[2] is not None:
            cmd += " Z%.3f" % xyz[2]
        grbl = self.grblWriter

        def task():
            grbl.wait_idle()
            grbl.do_command(cmd)
            grbl.update_position()

        return self.run_task(task, drop_if_busy=False)


class JogHelper1_1(JogHelper):
    """Jogging for Grbl >= 1.1, using the $J= jog commands and the jog cancel real time command"""

    def relative_move(self, xyz, feed=None):
        if all(v == 0 for v in xyz):
            return self.stop_jog()
        if feed is None or feed <= 0:
            feed = pycnc_config.MAX_FEED_Z if xyz[2] != 0 else pycnc_config.MAX_FEED
        cmd = "$J=G91 G21 X%.3f Y%.3f Z%.3f F%d" % (xyz[0], xyz[1], xyz[2], feed)
        grbl = self.grblWriter

        def task():
            grbl.do_command(cmd)
            grbl.wait_idle()  # discrete move: wait until it's done before accepting another one
            grbl.update_position()

        return self.run_task(task)

    def continuous_move(self, xyz, feed):
        if all(v == 0 for v in xyz):
            return self.stop_jog()
        if feed is None or feed <= 0:
            feed = pycnc_config.MAX_FEED_Z if xyz[2] != 0 else pycnc_config.MAX_FEED

        # jog for the distance that can be travelled until the next event arrives
        travelDistance = pycnc_config.BTN_REPEAT * float(feed) / 60 / 1000
        plannedDistance = math.sqrt(xyz[0] ** 2 + xyz[1] ** 2 + xyz[2] ** 2)
        factor = travelDistance / plannedDistance
        cmd = "$J=G91 G21 X%.3f Y%.3f Z%.3f F%d" % (xyz[0] * factor, xyz[1] * factor, xyz[2] * factor, feed)
        grbl = self.grblWriter

        def task():
            grbl.do_command(cmd)
            grbl.update_position()

        return self.run_task(task)

    def stop_jog(self):
        if self.grblWriter is None:
            return False
        self.grblWriter.cancelJog()  # real time command: immediately, from the GUI thread
        grbl = self.grblWriter

        def task():
            grbl.wait_idle()
            grbl.update_position()

        return self.run_task(task, drop_if_busy=False)
