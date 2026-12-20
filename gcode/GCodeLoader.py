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

import traceback

from PySide6.QtCore import QThread, Signal

import pycnc_config
from gcode.GCodeAnalyzer import GCodeAnalyzer


class GCodeLoader(QThread):

    load_finished = Signal()
    load_error = Signal(object)

    def __init__(self, parent=None):
        QThread.__init__(self, parent)

        self.file = None
        self.gcode = None
        self.times = None
        self.bBox = None
        self.loaded = False
        self.totalTime = 0
        self.g0_feed = pycnc_config.G0_FEED

    def run(self):
        self.loaded = False
        gcode = []
        times = []

        analyzer = GCodeAnalyzer()
        analyzer.fastf = self.g0_feed

        try:
            with open(self.file, encoding='ascii', errors='replace') as f:
                for line in f:
                    analyzer.Analyze(line)
                    gcode.append(line)
                    times.append(analyzer.getTravelTime() * 60)  # time returned is in minutes: convert to seconds
        except Exception as e:
            traceback.print_exc()
            self.load_error.emit("%s" % e)
            return

        if not gcode:
            self.load_error.emit("empty file")
            return

        self.gcode = gcode
        self.times = times
        self.totalTime = times[-1]
        self.bBox = analyzer.getBoundingBox()
        self.loaded = True
        self.load_finished.emit()

    def load(self, file):
        self.file = file
        self.start()
