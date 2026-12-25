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

"""Places a window at the edge of the screen, so that run_simulation.py can show its programs side by side"""

from PySide6.QtCore import QTimer

PLACES = ('right', 'bottom-left')


def addPlaceArgument(parser):
    parser.add_argument("--place", choices=PLACES, help="where to put the window on the screen (not on Wayland)")


def placeWindow(window, place):
    """To be called after show(): the size of the window frame is only known a moment later"""
    if place is None:
        return

    def move():
        area = window.screen().availableGeometry()
        frame = window.frameGeometry()
        if place == 'right':
            window.move(max(area.left(), area.right() + 1 - frame.width()), area.top())
        else:
            window.move(area.left(), max(area.top(), area.bottom() + 1 - frame.height()))

    QTimer.singleShot(300, move)
