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

# Converts modal (grbl-style) gcode lines such as "X10 Y5" (implicitly repeating the last G0-G3)
# into explicit commands that the GCodeAnalyzer understands.
# (The original version also added the last Y word to lines with only X and vice versa: this was wrong for
# relative moves and for imperial units, and is not needed because the analyzer keeps the last position.)

import fileinput
import re

_gcodeRe = re.compile(r'^G\s*([0-9]+(?:\.[0-9]+)?)')


class GCodeConverter:

    def __init__(self):
        self.lastG = 'G0'

    def convert(self, line):
        line = line.strip().upper()
        if line.startswith('G'):
            m = _gcodeRe.match(line)
            if m is None:
                return line
            try:
                gcodeVal = float(m.group(1))
            except ValueError:
                return line
            if gcodeVal not in (0, 1, 2, 3):  # if it's not a movement gcode then don't modify
                return line
            self.lastG = 'G%d' % int(gcodeVal)
            return line
        elif line.startswith('X') or line.startswith('Y') or line.startswith('Z'):
            return self.lastG + ' ' + line
        else:
            return line


if __name__ == "__main__":
    conv = GCodeConverter()
    for line in fileinput.input():
        print(conv.convert(line))
