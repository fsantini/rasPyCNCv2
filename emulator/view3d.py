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

"""3D view of the emulated machine: the tool path, the probe surface and the spindle. Needs pyqtgraph and PyOpenGL."""

import math

import numpy as np
import pyqtgraph.opengl as gl
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QVector3D

from emulator.toolpath_style import LIMITS_COLOR, STYLES, segmentStyle, workingArea

COLORS = {name: QColor(color).getRgbF() for name, (_, color) in STYLES.items()}
COLORS['rapid'] = QColor('#8a8a8a').getRgbF()  # thin light gray lines are hard to see in 3D

CHUNK = 5000  # segments per line item: only the last item is sent again to the graphics card when the path grows
BLOCK = 50.0  # the size of the surface is a multiple of this (mm)
AXES_LENGTH = 15.0


def cylinder(r0, r1, z, length, cols, color):
    mesh = gl.MeshData.cylinder(rows=1, cols=cols, radius=[r0, r1], length=length)
    vertices = mesh.vertexes()
    vertices[:, 2] += z
    return gl.GLMeshItem(vertexes=vertices, faces=mesh.faces(), smooth=False, shader='shaded', color=color,
                         glOptions='opaque')


class Spindle:
    """The tool tip is at the origin of the items"""

    HEIGHT = 64.0

    def __init__(self, view):
        steel, dark, body = (1, 1, 1, 1), (0.6, 0.6, 0.65, 1), (0.4, 0.65, 1, 1)
        # few sides, so that the rotation is visible
        self.rotating = [cylinder(0, 1.5, 0, 3, 4, steel), cylinder(1.5, 1.5, 3, 15, 4, steel),
                         cylinder(3, 6, 18, 2, 6, dark), cylinder(6, 6, 20, 6, 6, dark)]
        self.fixed = [cylinder(6, 11, 26, 3, 32, body), cylinder(11, 11, 29, 35, 32, body),
                      cylinder(11, 0, self.HEIGHT, 0.01, 32, body)]
        self.angle = 0
        self.position = None
        for item in self.rotating + self.fixed:
            view.addItem(item)

    def update(self, position, running):
        if position == self.position and not running:
            return
        self.position = position
        if running:
            self.angle = (self.angle + 25) % 360
        for item in self.rotating + self.fixed:
            item.resetTransform()
            if item in self.rotating:
                item.rotate(self.angle, 0, 0, 1)
            item.translate(*position)


class MachineView3D(gl.GLViewWidget):
    """Left button: rotate. Right or middle button: pan. Wheel: zoom. Double click: fit the view again."""

    def __init__(self, emulator, parent=None):
        gl.GLViewWidget.__init__(self, parent)
        self.emulator = emulator
        self.setMinimumSize(300, 250)
        self.setBackgroundColor('#f4f6f8')
        self.setToolTip("Drag: rotate. Right button: pan. Wheel: zoom. Double click: fit the view")
        self.autoFit = True  # until the user moves the camera
        self.index = 0
        self.epoch = None
        self.pathItems = []
        self.vertices = []  # of the last path item
        self.colors = []
        self.contents = None  # limits of the tool path, the tool and the work origin
        self.area = None  # between the limit switches, if they are enabled
        self.low = self.high = None  # limits of what is shown, with the area
        self.surfaceKey = None
        self.origin = None

        self.surfaceItem = gl.GLMeshItem(smooth=False, color=(0.55, 0.45, 0.3, 0.35), glOptions='translucent')
        self.surfaceItem.setDepthValue(10)  # transparent: drawn after everything else
        self.gridItem = gl.GLLinePlotItem(mode='lines', color=(0.45, 0.4, 0.3, 0.5), glOptions='translucent')
        self.originItem = gl.GLLinePlotItem(mode='lines', width=3, glOptions='opaque')
        self.areaItem = gl.GLLinePlotItem(mode='lines', width=2, color=QColor(LIMITS_COLOR).getRgbF(), glOptions='opaque')
        self.areaItem.setVisible(False)
        for item in (self.surfaceItem, self.gridItem, self.originItem, self.areaItem):
            self.addItem(item)
        self.spindle = Spindle(self)
        self.setCameraPosition(elevation=30, azimuth=-60)
        self.refresh()

    # ---------------------------------------------------------------- contents

    def refresh(self):
        new, index, epoch = self.emulator.toolpath_segments(self.index)
        snap = self.emulator.snapshot()
        if epoch != self.epoch:
            self.epoch = epoch
            self._clearPath()
            new, index, _ = self.emulator.toolpath_segments(0)
        self.index = index
        if new:
            self._addPath(new, snap['origin'][2])
        if snap['origin'] != self.origin:
            self.origin = snap['origin']
            self._drawOrigin()
        x, y, z = snap['tool']
        self._include([snap['tool'], (x, y, z + Spindle.HEIGHT), snap['origin']])
        self._updateArea(workingArea(snap))
        self._drawSurface()
        self.spindle.update(snap['tool'], snap['spindle'] != 'M5')

    def _clearPath(self):
        for item in self.pathItems:
            self.removeItem(item)
        self.pathItems = []
        self.vertices = []
        self.colors = []
        self.contents = None

    def _addPath(self, segments, workZ0):
        for start in range(0, len(segments), CHUNK):
            part = segments[start:start + CHUNK]
            if not self.pathItems or len(self.vertices) >= 2 * CHUNK:
                self.pathItems.append(gl.GLLinePlotItem(mode='lines', width=2, glOptions='opaque'))
                self.addItem(self.pathItems[-1])
                self.vertices = []
                self.colors = []
            for s in part:
                self.vertices += [s[0:3], s[3:6]]
                self.colors += [COLORS[segmentStyle(s, workZ0)]] * 2
            self.pathItems[-1].setData(pos=np.array(self.vertices, dtype=np.float32),
                                       color=np.array(self.colors, dtype=np.float32))
            self._include([s[0:3] for s in part] + [s[3:6] for s in part])

    def _include(self, points):
        points = np.array(points)
        low, high = points.min(axis=0), points.max(axis=0)
        if self.contents is not None:
            low, high = np.minimum(low, self.contents[0]), np.maximum(high, self.contents[1])
        self.contents = low, high

    def _updateArea(self, area):
        if area != self.area:
            self.area = area
            self.areaItem.setVisible(area is not None)
            if area is not None:
                corners = np.array([[area[i >> axis & 1][axis] for axis in range(3)] for i in range(8)], dtype=np.float32)
                edges = [(i, i | 1 << axis) for i in range(8) for axis in range(3) if not i >> axis & 1]
                self.areaItem.setData(pos=corners[np.array(edges).flatten()])
        self._updateLimits()

    def _updateLimits(self):
        """The limits of the view, in steps of BLOCK in X and Y"""
        low, high = (limit.copy() for limit in self.contents)
        if self.area is not None:
            low, high = np.minimum(low, self.area[0]), np.maximum(high, self.area[1])
        low[:2] = np.floor((low[:2] - 10) / BLOCK) * BLOCK
        high[:2] = np.ceil((high[:2] + 10) / BLOCK) * BLOCK
        if self.low is not None:
            if (low == self.low).all() and (high == self.high).all():
                return
        self.low, self.high = low, high
        if self.autoFit:
            self.fit()

    def _drawSurface(self):
        x0, y0 = self.low[:2]
        x1, y1 = self.high[:2]
        z = self.emulator.probe_surface
        corners = [(x, y, z(x, y)) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        if corners == self.surfaceKey:
            return
        self.surfaceKey = corners
        self.surfaceItem.setMeshData(vertexes=np.array(corners, dtype=np.float32),
                                     faces=np.array([[0, 1, 2], [0, 2, 3]], dtype=np.uint32))
        step = 10.0 if max(x1 - x0, y1 - y0) <= 500 else BLOCK
        lines = []
        for x in np.arange(x0, x1 + step / 2, step):
            lines += [(x, y0, z(x, y0)), (x, y1, z(x, y1))]
        for y in np.arange(y0, y1 + step / 2, step):
            lines += [(x0, y, z(x0, y)), (x1, y, z(x1, y))]
        self.gridItem.setData(pos=np.array(lines, dtype=np.float32))

    def _drawOrigin(self):
        """The work zero: X red, Y green, Z blue"""
        o = np.array(self.origin)
        points, colors = [], []
        for axis, color in enumerate(((0.85, 0.1, 0.1, 1), (0.1, 0.6, 0.1, 1), (0.1, 0.2, 0.9, 1))):
            end = o.copy()
            end[axis] += AXES_LENGTH
            points += [o, end]
            colors += [color, color]
        self.originItem.setData(pos=np.array(points, dtype=np.float32), color=np.array(colors, dtype=np.float32))

    # ---------------------------------------------------------------- camera

    def fit(self):
        center = (self.low + self.high) / 2.0
        size = math.dist(self.low, self.high)
        self.setCameraPosition(pos=QVector3D(*(float(c) for c in center)), distance=max(120.0, size * 1.1))

    def mousePressEvent(self, event):
        self.mousePos = event.position()

    def mouseMoveEvent(self, event):
        if event.buttons() & (Qt.MouseButton.RightButton | Qt.MouseButton.MiddleButton):
            diff = event.position() - self.mousePos
            self.mousePos = event.position()
            self.autoFit = False
            self.pan(diff.x(), diff.y(), 0, relative='view')
        elif event.buttons() & Qt.MouseButton.LeftButton:
            self.autoFit = False
            gl.GLViewWidget.mouseMoveEvent(self, event)

    def wheelEvent(self, event):
        self.autoFit = False
        gl.GLViewWidget.wheelEvent(self, event)

    def mouseDoubleClickEvent(self, event):
        self.mousePos = event.position()
        self.autoFit = True
        self.setCameraPosition(elevation=30, azimuth=-60)
        self.fit()
