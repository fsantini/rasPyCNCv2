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

# Joypad jogger. Despite the (historical) name, it doesn't run its own thread anymore: the events are read by the
# shared InputHub reader thread and processed here, in the GUI thread.

import math
import time

from PySide6.QtCore import QTimer

import pycnc_config
from Joggers.AbstractJogger import AbstractJogger
from pyJoy.JoyEvdev import JoyEvdev

EVENT_MIN_INTERVAL = 20  # ms
EVENT_INTERVAL = pycnc_config.BTN_REPEAT


class JoyJogThread(AbstractJogger, JoyEvdev):

    def __init__(self, parent=None):
        AbstractJogger.__init__(self, parent)
        self.initJoy()
        self.accumulatedMove = None
        self.moving = False
        self.eventTimer = QTimer(self)
        self.eventTimer.timeout.connect(self.sendMoveEvent)
        self.movementConfig = [pycnc_config.JOY_XAXIS_MAP, pycnc_config.JOY_YAXIS_MAP, pycnc_config.JOY_ZAXIS_MAP]
        self.parent = None
        self.lastEvent = 0

    def _setMovement(self, movementAxis, value):
        if self.accumulatedMove is None:
            self.accumulatedMove = [0, 0, 0]
        self.accumulatedMove[movementAxis] = value

    def processButtonMovement(self, buttonNumber, value):
        val = 1 if value >= self.BUTTON_DOWN else 0  # 2 is autorepeat: still pressed
        for movementAxis, config in enumerate(self.movementConfig):
            if buttonNumber in config['btns']:
                self._setMovement(movementAxis, val * config['btnsMult'][config['btns'].index(buttonNumber)])

    def processAxisMovement(self, axisCode, value):
        for movementAxis, config in enumerate(self.movementConfig):
            if axisCode in config['axes']:
                self._setMovement(movementAxis, config['axesMult'][config['axes'].index(axisCode)] * value)

    def processHatMovement(self, hatCode, value):
        for movementAxis, config in enumerate(self.movementConfig):
            if hatCode in config['hats']:
                self._setMovement(movementAxis, config['hatsMult'][config['hats'].index(hatCode)] * value)

    def processButton(self, code, value):
        buttonNumber = pycnc_config.JOY_BUTTONS.index(code)

        if value == self.BUTTON_DOWN:
            if buttonNumber == pycnc_config.BTN_ZERO:
                self.home_update_event.emit([0, 0, 0])
            elif buttonNumber == pycnc_config.BTN_ZEROZ:
                self.home_update_event.emit([None, None, 0])
            elif buttonNumber == pycnc_config.BTN_HOME:
                self.absolute_move_event.emit([0, 0, 0], None)
            elif buttonNumber == pycnc_config.BTN_OK:
                self.exit_event.emit(True)  # exit with true
            elif buttonNumber == pycnc_config.BTN_CANCEL:
                self.exit_event.emit(False)

        self.processButtonMovement(buttonNumber, value)

    def processAxes(self, axesCode, value):
        self.processAxisMovement(axesCode, value)

    def processHat(self, hatCode, value):
        self.processHatMovement(hatCode, value)

    def sendMoveEvent(self):
        xyz = self.accumulatedMove
        if xyz is None:
            self.eventTimer.stop()
            return

        # go slower in Z moves
        if xyz[2] != 0:  # Z axis
            minFeed = pycnc_config.MIN_FEED_Z
            maxFeed = pycnc_config.MAX_FEED_Z
        else:
            minFeed = pycnc_config.MIN_FEED
            maxFeed = pycnc_config.MAX_FEED

        feed = minFeed + int(math.sqrt(xyz[0] ** 2 + xyz[1] ** 2 + xyz[2] ** 2) * (maxFeed - minFeed) / 10)
        feed = max(minFeed, min(maxFeed, feed))

        self.moving = True
        self.continuous_move_event.emit(list(xyz), feed)

    def stopMovement(self):
        self.accumulatedMove = None
        if self.eventTimer.isActive():
            self.eventTimer.stop()
        if self.moving:
            self.moving = False
            self.continuous_move_event.emit([0, 0, 0], 0)  # stop the jog

    def processSYN(self):
        if self.accumulatedMove is None:
            return

        if all(move == 0 for move in self.accumulatedMove):
            self.stopMovement()
            return

        t = time.time()
        if (t - self.lastEvent) * 1000 < EVENT_MIN_INTERVAL:
            # too many events (e.g. analog stick): the timer will send the current movement anyway
            if not self.eventTimer.isActive():
                self.eventTimer.start(EVENT_INTERVAL)
            return

        self.lastEvent = t
        # keep sending events to keep jogging while a button is pressed
        self.sendMoveEvent()  # send one event now
        self.eventTimer.start(EVENT_INTERVAL)

    def start(self):
        JoyEvdev.start(self)

    def stop(self):
        JoyEvdev.stop(self)

    def resetInputState(self):
        # the jogger was deactivated (or the device disconnected) while moving: stop
        self.stopMovement()

    # attach this jogger to a particular widget. Use for example to install a keyboard filter
    def install(self, widget):
        self.parent = widget
