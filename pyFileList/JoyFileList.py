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


from PySide6.QtCore import Signal

from pyFileList.filelist import FileList
from pyJoy.JoyEvdev import JoyEvdevUIEventGenerator


class JoyFileList(FileList):

    ok_clicked = Signal(object)
    cancel_clicked = Signal(object)

    def __init__(self, parent=None):
        FileList.__init__(self, parent)
        self.joyEventGen = JoyEvdevUIEventGenerator(self)

        self.joyEventGen.event_ok.connect(self.okClicked)
        self.joyEventGen.event_cancel.connect(self.cancelClicked)
        self.joyEventGen.event_select.connect(self.event_select)
        self.joyEventGen.event_right.connect(self.toggleView)
        self.joyEventGen.event_left.connect(self.toggleView)
        self.joyEventGen.event_up.connect(self.event_up)
        self.joyEventGen.event_down.connect(self.event_down)

        self.currentView = 'FileView'
        self.lastSelPart = 0
        self.lastSelFile = 0
        self.selectFile(0)

    def toggleView(self):
        if self.currentView == 'FileView':
            # move to partition view
            self.lastSelFile = max(0, self.getSelFileIndex())
            self.unselectFiles()
            self.currentView = 'PartView'
            self.selectPart(self.lastSelPart)
        else:
            self.lastSelPart = max(0, self.getSelPartIndex())
            self.unselectParts()
            self.currentView = 'FileView'
            self.selectFile(self.lastSelFile)

    def _step(self, delta):
        if self.currentView == 'FileView':
            if not self.files: return
            self.selectFile((self.getSelFileIndex() + delta) % len(self.files))
        else:
            if not self.parts: return
            self.selectPart((self.getSelPartIndex() + delta) % len(self.parts))

    def event_up(self):
        self._step(-1)  # select the previous file in the list

    def event_down(self):
        self._step(+1)  # select the next file in the list

    def populateFiles(self):
        # whenever we are populating the files, the last file selection is erased
        self.lastSelFile = 0
        FileList.populateFiles(self)
        if getattr(self, 'currentView', 'FileView') == 'FileView':
            self.selectFile(0)

    def event_select(self):
        if self.currentView == 'FileView':
            self.fileChanged()
        else:
            self.partChanged()

    def startJoy(self):
        self.joyEventGen.start()

    def stopJoy(self):
        self.joyEventGen.stop()

    def okClicked(self):
        if self.currentView == 'PartView':
            self.event_select()
            return
        self.fileChanged()
        if not self.currentFile:
            return  # a directory was opened (or nothing is selected): stay in the file list
        self.stopJoy()
        self.ok_clicked.emit(self.currentFile)

    def cancelClicked(self):
        self.stopJoy()
        self.cancel_clicked.emit("")
