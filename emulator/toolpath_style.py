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

"""How the tool path is colored, in the 2D and 3D views of the Grbl emulator"""

STYLES = {  # name -> (legend, color)
    'rapid': ("rapid", '#bbbbbb'),
    'air': ("feed above work Z0", '#1e88e5'),
    'cut': ("feed below work Z0", '#d84315'),
    'jog': ("jog", '#43a047'),
    'probe': ("probe", '#8e24aa'),
    'home': ("homing", '#fb8c00'),
}

LIMITS_COLOR = '#c2185b'


def segmentStyle(segment, workZ0):
    """The style name of a segment of GrblEmulator.toolpath_segments()"""
    kind = segment[6]
    if kind in ('jog', 'probe', 'home'):
        return kind
    if kind == 0:
        return 'rapid'
    return 'cut' if min(segment[2], segment[5]) < workZ0 - 1e-6 else 'air'


def workingArea(snapshot):
    """The opposite corners of the volume between the limit switches, or None if they are disabled"""
    if not snapshot['limits']:
        return None
    return tuple(-t for t in snapshot['travel']), (0.0, 0.0, 0.0)
