# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'splash.ui'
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
from PySide6.QtWidgets import (QApplication, QLabel, QPushButton, QSizePolicy,
    QWidget)

class Ui_Splash(object):
    def setupUi(self, Splash):
        if not Splash.objectName():
            Splash.setObjectName(u"Splash")
        Splash.resize(480, 320)
        self.label = QLabel(Splash)
        self.label.setObjectName(u"label")
        self.label.setGeometry(QRect(0, 110, 480, 71))
        font = QFont()
        font.setFamilies([u"FreeSans"])
        font.setPointSize(20)
        self.label.setFont(font)
        self.label.setAlignment(Qt.AlignCenter)
        self.AbortButton = QPushButton(Splash)
        self.AbortButton.setObjectName(u"AbortButton")
        self.AbortButton.setGeometry(QRect(154, 189, 181, 71))
        font1 = QFont()
        font1.setFamilies([u"FreeSans"])
        font1.setPointSize(27)
        font1.setBold(False)
        font1.setKerning(True)
        self.AbortButton.setFont(font1)

        self.retranslateUi(Splash)

        QMetaObject.connectSlotsByName(Splash)
    # setupUi

    def retranslateUi(self, Splash):
        Splash.setWindowTitle(QCoreApplication.translate("Splash", u"Form", None))
        self.label.setText(QCoreApplication.translate("Splash", u"Some text here", None))
        self.AbortButton.setText(QCoreApplication.translate("Splash", u"Abort", None))
    # retranslateUi

