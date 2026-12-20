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

import os
import os.path
import re
import sys

import psutil
from PySide6.QtCore import QItemSelectionModel
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QApplication, QWidget

import pycnc_config
from pyFileList.filelist_ui import Ui_FileList
from string_format import config_string_format


class FileList(Ui_FileList, QWidget):
    def __init__(self, parent=None):
        QWidget.__init__(self, parent)
        self.setupUi(self)

        # replace button text with config placeholders
        self.OKButton.setText(config_string_format(self.OKButton.text()))
        self.CancelButton.setText(config_string_format(self.CancelButton.text()))

        ## config params
        self.path = os.path.abspath(".")
        self.fileFilters = [re.compile(p, re.I) for p in pycnc_config.GCODE_PATTERN]
        self.showHidden = False
        self.currentFile = ""
        self.files = []
        self.parts = []

        # setup list models
        self.modelParts = QStandardItemModel(self.listView_left)
        self.listView_left.setModel(self.modelParts)

        self.modelFiles = QStandardItemModel(self.listView_right)
        self.listView_right.setModel(self.modelFiles)

        # populate lists
        self.populateDevices()

        # connect signals
        self.listView_left.clicked.connect(self.partChanged)
        self.listView_right.clicked.connect(self.fileChanged)
        self.OKButton.clicked.connect(self.okClicked)
        self.CancelButton.clicked.connect(self.cancelClicked)
        self.populateFiles()

    @staticmethod
    def _makeItem(text, bold=False):
        item = QStandardItem(text)
        item.setCheckable(False)
        item.setEditable(False)
        font = item.font()
        font.setBold(bold)
        item.setFont(font)
        return item

    # load partitions
    def populateDevices(self):
        self.modelParts.clear()
        self.parts = []

        mountpoints = [part.mountpoint for part in psutil.disk_partitions()]
        mountpoints += [m for m in pycnc_config.EXTRA_MOUNTPOINTS if os.path.isdir(m) and m not in mountpoints]
        for mountpoint in mountpoints:
            self.modelParts.appendRow(self._makeItem(mountpoint))
            self.parts.append(mountpoint)

    def fileChanged(self, *args):
        selIndex = self.getSelFileIndex()
        self.currentFile = ""
        if selIndex == -1:
            return
        selFile = self.files[selIndex]

        # is a directory clicked upon? change path
        if os.path.isdir(os.path.abspath(selFile)):
            self.path = os.path.abspath(selFile)
            self.populateFiles()
        else:
            self.currentFile = os.path.abspath(selFile)

    # call this when a partition is changed to reload files
    def partChanged(self, *args):
        selIndex = self.getSelPartIndex()
        if selIndex == -1: return
        selPart = self.parts[selIndex]
        self.path = os.path.abspath(selPart)
        self.populateFiles()

    # generic method to get the selected index of a listview
    def _getSelIndex(self, listView):
        sel = listView.selectionModel().selectedRows()
        if len(sel) == 0: return -1
        return sel[0].row()

    def _unselectView(self, listView):
        listView.selectionModel().clearSelection()

    def _selectIndex(self, listView, model, index):
        self._unselectView(listView)
        if model.rowCount() == 0:
            return
        mIndex = model.index(index, 0)
        listView.selectionModel().select(mIndex, QItemSelectionModel.SelectionFlag.Select)
        listView.scrollTo(mIndex)

    def getSelFileIndex(self):
        return self._getSelIndex(self.listView_right)

    def unselectFiles(self):
        self._unselectView(self.listView_right)

    def selectFile(self, fileIndex):
        self._selectIndex(self.listView_right, self.modelFiles, fileIndex)

    def getSelPartIndex(self):
        return self._getSelIndex(self.listView_left)

    # clear selections in the UI
    def unselectParts(self):
        self._unselectView(self.listView_left)

    # select a specific partition in the UI
    def selectPart(self, partIndex):
        self._selectIndex(self.listView_left, self.modelParts, partIndex)

    # decides whether to add a file to the list depending on filename
    def acceptFile(self, f):
        return any(pattern.match(f) for pattern in self.fileFilters)

    def populateFiles(self):
        dirs = ['..']  # this is the first directory always
        files = []
        try:
            entries = sorted(os.listdir(self.path))
        except OSError as e:
            print("Cannot list %s: %s" % (self.path, e))
            entries = []
        for f in entries:
            fpath = os.path.join(self.path, f)
            if not self.showHidden and f.startswith('.'): continue
            if os.path.isdir(fpath):
                dirs.append(f)
            elif self.acceptFile(f):  # only add files corresponding to a certain filter
                files.append(f)

        self.files = []
        # update view
        self.modelFiles.clear()
        for d in dirs:
            self.modelFiles.appendRow(self._makeItem(d, bold=True))  # make dirs bold
            self.files.append(os.path.join(self.path, d))

        for f in files:
            self.modelFiles.appendRow(self._makeItem(f))
            self.files.append(os.path.join(self.path, f))

    def okClicked(self):
        print(self.currentFile)
        self.close()

    def cancelClicked(self):
        print("Cancelled")
        self.close()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = FileList()
    window.show()
    sys.exit(app.exec())
