# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'filelist.ui'
##
## Created by: Qt User Interface Compiler version 6.12.1
##
## WARNING! All changes made in this file will be lost when recompiling UI file!
################################################################################

from PySide6.QtCore import (QCoreApplication, QDate, QDateTime, QLocale,
    QMetaObject, QObject, QPoint, QRect,
    QSize, QTime, QUrl, Qt)
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QCursor,
    QFont, QFontDatabase, QGradient, QIcon,
    QImage, QKeySequence, QLinearGradient, QPainter,
    QPalette, QPixmap, QRadialGradient, QTransform)
from PySide6.QtWidgets import (QApplication, QListView, QPushButton, QSizePolicy,
    QWidget)

class Ui_FileList(object):
    def setupUi(self, FileList):
        if not FileList.objectName():
            FileList.setObjectName(u"FileList")
        FileList.resize(480, 321)
        self.listView_right = QListView(FileList)
        self.listView_right.setObjectName(u"listView_right")
        self.listView_right.setGeometry(QRect(150, 10, 321, 236))
        font = QFont()
        font.setPointSize(16)
        font.setBold(True)
        self.listView_right.setFont(font)
        self.listView_left = QListView(FileList)
        self.listView_left.setObjectName(u"listView_left")
        self.listView_left.setGeometry(QRect(0, 10, 141, 236))
        self.listView_left.setFont(font)
        self.OKButton = QPushButton(FileList)
        self.OKButton.setObjectName(u"OKButton")
        self.OKButton.setGeometry(QRect(0, 255, 231, 61))
        font1 = QFont()
        font1.setFamilies([u"FreeSans"])
        font1.setPointSize(27)
        font1.setBold(True)
        self.OKButton.setFont(font1)
        self.CancelButton = QPushButton(FileList)
        self.CancelButton.setObjectName(u"CancelButton")
        self.CancelButton.setGeometry(QRect(240, 255, 231, 61))
        self.CancelButton.setFont(font1)

        self.retranslateUi(FileList)

        QMetaObject.connectSlotsByName(FileList)
    # setupUi

    def retranslateUi(self, FileList):
        FileList.setWindowTitle(QCoreApplication.translate("FileList", u"Form", None))
        self.OKButton.setText(QCoreApplication.translate("FileList", u"OK (%BTN_OK+1%)", None))
        self.CancelButton.setText(QCoreApplication.translate("FileList", u"Cancel (%BTN_CANCEL+1%)", None))
    # retranslateUi

