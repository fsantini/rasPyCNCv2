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

# ShuttleXpress jogger. Events are read by the shared InputHub reader thread and processed in the GUI thread.
#  - keep an axis button (1-3) pressed and turn the wheel: continuous jog, speed proportional to the wheel position
#  - keep an axis button pressed and turn the dial: move by steps (button 5 changes the step size)
#  - axis button + button 4: set the work coordinate of that axis to 0

import math

from PySide6.QtCore import QTimer

import pycnc_config
from Joggers.AbstractJogger import AbstractJogger
from pyJoy.JoyEvdev import JoyEvdev, EV_SYN, SYN_REPORT


class ShuttleJogger(AbstractJogger, JoyEvdev):

    # codes
    BUTTON_1 = pycnc_config.SHUTTLE_BUTTON_1
    BUTTON_2 = pycnc_config.SHUTTLE_BUTTON_2
    BUTTON_3 = pycnc_config.SHUTTLE_BUTTON_3
    BUTTON_4 = pycnc_config.SHUTTLE_BUTTON_4
    BUTTON_5 = pycnc_config.SHUTTLE_BUTTON_5

    BUTTONS = [BUTTON_1, BUTTON_2, BUTTON_3, BUTTON_4, BUTTON_5]
    XYZBUTTONS = [BUTTON_1, BUTTON_2, BUTTON_3]
    STEPSIZE = pycnc_config.SHUTTLE_STEPSIZES

    WHEEL = pycnc_config.SHUTTLE_WHEEL
    DIAL = pycnc_config.SHUTTLE_DIAL

    identifier = pycnc_config.SHUTTLE_IDENTIFIER

    def __init__(self, parent=None):
        AbstractJogger.__init__(self, parent)
        self.initJoy()
        self.jogWidget = None
        self.originalText = ""
        self.wheelTimer = QTimer(self)
        self.wheelTimer.timeout.connect(self.sendWheelMove)
        self.wheelMoving = False
        self.currentStepSizeIndex = 0
        self.resetInputState()

    def resetInputState(self):
        self.eventBlock = None
        self.dialStatus = None
        self.wheelStatus = 0
        self.activeAxis = 0
        self._updateWheel()

    def start(self):
        JoyEvdev.start(self)

    def stop(self):
        JoyEvdev.stop(self)

    def handleInputEvent(self, etype, code, value):
        value = int(value)
        if etype == EV_SYN:
            if code == SYN_REPORT:
                self.process_events()  # the block is closed
            return
        if code == self.WHEEL:
            self.eventBlock = (code, value)  # this is the most important event
        elif code in self.BUTTONS:
            self.eventBlock = (code, value)
        elif code == self.DIAL and self.eventBlock is None:
            # a dial event is always sent; only process it if there is no other event in the pipeline
            self.eventBlock = (code, value)

    def process_events(self):
        # process the event block
        if self.eventBlock is None:
            return
        code, value = self.eventBlock
        self.eventBlock = None

        if code in self.BUTTONS:
            if value == self.BUTTON_DOWN:
                if code == self.BUTTON_1:
                    self.activeAxis = 1  # X
                elif code == self.BUTTON_2:
                    self.activeAxis = 2  # Y
                elif code == self.BUTTON_3:
                    self.activeAxis = 3  # z
                elif code == self.BUTTON_4:
                    # zero the active axis
                    if self.activeAxis != 0:
                        homeList = [None, None, None]
                        homeList[self.activeAxis - 1] = 0.0  # set the active axis coordinate to 0.0
                        self.home_update_event.emit(homeList)
                elif code == self.BUTTON_5:
                    # change step size for dial jog
                    self.currentStepSizeIndex = (self.currentStepSizeIndex + 1) % len(self.STEPSIZE)
                    if self.jogWidget is not None:
                        self.jogWidget.posGroup.setTitle("%s - Step: %.1f" % (self.originalText, self.STEPSIZE[self.currentStepSizeIndex]))

            if value == self.BUTTON_UP:  # if an axis button is released, disable motion control
                if code in self.XYZBUTTONS:
                    self.activeAxis = 0
                    self.wheelStatus = 0

        if code == self.WHEEL:
            self.wheelStatus = pycnc_config.SHUTTLE_WHEEL_TO_MOVEMENT_TRANSFORMATION(value)

        if code == self.DIAL:
            self.wheelStatus = 0  # a dial event sets the wheel to 0
            if self.dialStatus is None:
                self.dialStatus = value

            currentDelta = value - self.dialStatus
            if math.fabs(currentDelta) > 100:  # the rotary encoder overflowed
                if currentDelta < 0:
                    currentDelta = 255 + currentDelta
                else:
                    currentDelta = currentDelta - 255

            self.dialStatus = value

            if self.activeAxis != 0 and currentDelta != 0:
                xyz = [0.0, 0.0, 0.0]
                xyz[self.activeAxis - 1] = float(currentDelta) * self.STEPSIZE[self.currentStepSizeIndex]
                self.relative_move_event.emit(xyz, -1)

        self._updateWheel()

    def _updateWheel(self):
        if self.activeAxis != 0 and self.wheelStatus != 0:
            if not self.wheelTimer.isActive():
                self.sendWheelMove()
                self.wheelTimer.start(pycnc_config.BTN_REPEAT)  # limit events to 1 each BTN_REPEAT
        else:
            if self.wheelTimer.isActive():
                self.wheelTimer.stop()
            if self.wheelMoving:
                self.wheelMoving = False
                self.continuous_move_event.emit([0, 0, 0], 0)

    def sendWheelMove(self):
        if self.activeAxis == 0 or self.wheelStatus == 0:
            return
        if self.activeAxis == 3:  # Z axis
            minFeed = pycnc_config.MIN_FEED_Z
            maxFeed = pycnc_config.MAX_FEED_Z
        else:
            minFeed = pycnc_config.MIN_FEED
            maxFeed = pycnc_config.MAX_FEED

        xyz = [0.0, 0.0, 0.0]
        xyz[self.activeAxis - 1] = float(self.wheelStatus)

        feed = minFeed + int(math.sqrt(xyz[0] ** 2 + xyz[1] ** 2 + xyz[2] ** 2) * (maxFeed - minFeed) / 10)
        feed = max(minFeed, min(maxFeed, feed))
        self.wheelMoving = True
        self.continuous_move_event.emit(xyz, feed)

    # attach this jogger to a particular widget. Use for example to install a keyboard filter
    def install(self, widget):
        self.jogWidget = widget
        self.originalText = widget.posGroup.title()
