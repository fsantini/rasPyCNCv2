# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'runWidget.ui'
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
from PySide6.QtWidgets import (QApplication, QGroupBox, QLabel, QLineEdit,
    QProgressBar, QPushButton, QSizePolicy, QWidget)
class Ui_runWidget(object):
    def setupUi(self, runWidget):
        if not runWidget.objectName():
            runWidget.setObjectName(u"runWidget")
        runWidget.resize(480, 320)
        self.fileLabel = QLabel(runWidget)
        self.fileLabel.setObjectName(u"fileLabel")
        self.fileLabel.setGeometry(QRect(10, 10, 461, 21))
        font = QFont()
        font.setPointSize(18)
        font.setBold(True)
        self.fileLabel.setFont(font)
        self.fileLabel.setCursor(QCursor(Qt.CursorShape.UpArrowCursor))
        self.fileLabel.setAlignment(Qt.AlignCenter)
        self.BBOxGroup = QGroupBox(runWidget)
        self.BBOxGroup.setObjectName(u"BBOxGroup")
        self.BBOxGroup.setEnabled(True)
        self.BBOxGroup.setGeometry(QRect(240, 50, 230, 121))
        font1 = QFont()
        font1.setPointSize(16)
        self.BBOxGroup.setFont(font1)
        self.xMinBBoxTxt = QLineEdit(self.BBOxGroup)
        self.xMinBBoxTxt.setObjectName(u"xMinBBoxTxt")
        self.xMinBBoxTxt.setGeometry(QRect(10, 30, 70, 41))
        font2 = QFont()
        font2.setPointSize(18)
        self.xMinBBoxTxt.setFont(font2)
        self.xMinBBoxTxt.setReadOnly(True)
        self.yMinBBoxTxt = QLineEdit(self.BBOxGroup)
        self.yMinBBoxTxt.setObjectName(u"yMinBBoxTxt")
        self.yMinBBoxTxt.setGeometry(QRect(80, 30, 70, 41))
        self.yMinBBoxTxt.setFont(font2)
        self.yMinBBoxTxt.setReadOnly(True)
        self.zMinBBoxTxt = QLineEdit(self.BBOxGroup)
        self.zMinBBoxTxt.setObjectName(u"zMinBBoxTxt")
        self.zMinBBoxTxt.setGeometry(QRect(150, 30, 70, 41))
        self.zMinBBoxTxt.setFont(font2)
        self.zMinBBoxTxt.setReadOnly(True)
        self.xMaxBBoxTxt = QLineEdit(self.BBOxGroup)
        self.xMaxBBoxTxt.setObjectName(u"xMaxBBoxTxt")
        self.xMaxBBoxTxt.setGeometry(QRect(10, 70, 70, 41))
        self.xMaxBBoxTxt.setFont(font2)
        self.xMaxBBoxTxt.setReadOnly(True)
        self.yMaxBBoxTxt = QLineEdit(self.BBOxGroup)
        self.yMaxBBoxTxt.setObjectName(u"yMaxBBoxTxt")
        self.yMaxBBoxTxt.setGeometry(QRect(80, 70, 70, 41))
        self.yMaxBBoxTxt.setFont(font2)
        self.yMaxBBoxTxt.setReadOnly(True)
        self.zMaxBBoxTxt = QLineEdit(self.BBOxGroup)
        self.zMaxBBoxTxt.setObjectName(u"zMaxBBoxTxt")
        self.zMaxBBoxTxt.setGeometry(QRect(150, 70, 70, 41))
        self.zMaxBBoxTxt.setFont(font2)
        self.zMaxBBoxTxt.setReadOnly(True)
        self.estTimeGroup = QGroupBox(runWidget)
        self.estTimeGroup.setObjectName(u"estTimeGroup")
        self.estTimeGroup.setGeometry(QRect(240, 165, 230, 80))
        self.estTimeGroup.setFont(font1)
        self.estTimeProgress = QProgressBar(self.estTimeGroup)
        self.estTimeProgress.setObjectName(u"estTimeProgress")
        self.estTimeProgress.setGeometry(QRect(10, 30, 211, 41))
        self.estTimeProgress.setFont(font2)
        self.estTimeProgress.setValue(24)
        self.StopButton = QPushButton(runWidget)
        self.StopButton.setObjectName(u"StopButton")
        self.StopButton.setGeometry(QRect(4, 50, 231, 266))
        icon = QIcon()
        icon.addFile(u"images/stop_btn.png", QSize(), QIcon.Mode.Normal, QIcon.State.Off)
        self.StopButton.setIcon(icon)
        self.StopButton.setIconSize(QSize(200, 200))
        self.PauseButton = QPushButton(runWidget)
        self.PauseButton.setObjectName(u"PauseButton")
        self.PauseButton.setGeometry(QRect(240, 255, 231, 61))
        font3 = QFont()
        font3.setFamilies([u"FreeSans"])
        font3.setPointSize(27)
        font3.setBold(True)
        self.PauseButton.setFont(font3)

        self.retranslateUi(runWidget)

        QMetaObject.connectSlotsByName(runWidget)
    # setupUi

    def retranslateUi(self, runWidget):
        runWidget.setWindowTitle(QCoreApplication.translate("runWidget", u"Form", None))
        self.fileLabel.setText(QCoreApplication.translate("runWidget", u"None", None))
        self.BBOxGroup.setTitle(QCoreApplication.translate("runWidget", u"Bounding box", None))
        self.xMinBBoxTxt.setText(QCoreApplication.translate("runWidget", u"1234", None))
        self.yMinBBoxTxt.setText(QCoreApplication.translate("runWidget", u"1234", None))
        self.zMinBBoxTxt.setText(QCoreApplication.translate("runWidget", u"1234", None))
        self.xMaxBBoxTxt.setText(QCoreApplication.translate("runWidget", u"1234", None))
        self.yMaxBBoxTxt.setText(QCoreApplication.translate("runWidget", u"1234", None))
        self.zMaxBBoxTxt.setText(QCoreApplication.translate("runWidget", u"1234", None))
        self.estTimeGroup.setTitle(QCoreApplication.translate("runWidget", u"Estimated time", None))
        self.estTimeProgress.setFormat(QCoreApplication.translate("runWidget", u"00:00:00", None))
        self.StopButton.setText("")
        self.PauseButton.setText(QCoreApplication.translate("runWidget", u"Pause", None))
    # retranslateUi

