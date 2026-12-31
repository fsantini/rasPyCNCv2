# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'probeWidget.ui'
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

class Ui_probeWidget(object):
    def setupUi(self, probeWidget):
        if not probeWidget.objectName():
            probeWidget.setObjectName(u"probeWidget")
        probeWidget.resize(480, 320)
        self.titleLabel = QLabel(probeWidget)
        self.titleLabel.setObjectName(u"titleLabel")
        self.titleLabel.setGeometry(QRect(5, 5, 470, 30))
        font = QFont()
        font.setPointSize(16)
        self.titleLabel.setFont(font)
        self.titleLabel.setWordWrap(True)
        self.titleLabel.setAlignment(Qt.AlignCenter)
        self.ZProbeButton = QPushButton(probeWidget)
        self.ZProbeButton.setObjectName(u"ZProbeButton")
        self.ZProbeButton.setGeometry(QRect(5, 45, 150, 55))
        font1 = QFont()
        font1.setFamilies([u"FreeSans"])
        font1.setPointSize(15)
        font1.setBold(True)
        self.ZProbeButton.setFont(font1)
        self.zLabel = QLabel(probeWidget)
        self.zLabel.setObjectName(u"zLabel")
        self.zLabel.setGeometry(QRect(165, 45, 310, 55))
        font2 = QFont()
        font2.setPointSize(11)
        self.zLabel.setFont(font2)
        self.zLabel.setWordWrap(True)
        self.zLabel.setAlignment(Qt.AlignLeading|Qt.AlignLeft|Qt.AlignVCenter)
        self.GridProbeButton = QPushButton(probeWidget)
        self.GridProbeButton.setObjectName(u"GridProbeButton")
        self.GridProbeButton.setGeometry(QRect(5, 110, 150, 55))
        self.GridProbeButton.setFont(font1)
        self.gridLabel = QLabel(probeWidget)
        self.gridLabel.setObjectName(u"gridLabel")
        self.gridLabel.setGeometry(QRect(165, 105, 310, 65))
        self.gridLabel.setFont(font2)
        self.gridLabel.setWordWrap(True)
        self.gridLabel.setAlignment(Qt.AlignLeading|Qt.AlignLeft|Qt.AlignVCenter)
        self.BacklashButton = QPushButton(probeWidget)
        self.BacklashButton.setObjectName(u"BacklashButton")
        self.BacklashButton.setGeometry(QRect(5, 175, 150, 55))
        self.BacklashButton.setFont(font1)
        self.backlashLabel = QLabel(probeWidget)
        self.backlashLabel.setObjectName(u"backlashLabel")
        self.backlashLabel.setGeometry(QRect(165, 170, 310, 65))
        self.backlashLabel.setFont(font2)
        self.backlashLabel.setWordWrap(True)
        self.backlashLabel.setAlignment(Qt.AlignLeading|Qt.AlignLeft|Qt.AlignVCenter)
        self.BackButton = QPushButton(probeWidget)
        self.BackButton.setObjectName(u"BackButton")
        self.BackButton.setGeometry(QRect(245, 250, 230, 62))
        self.BackButton.setFont(font1)

        self.retranslateUi(probeWidget)

        QMetaObject.connectSlotsByName(probeWidget)
    # setupUi

    def retranslateUi(self, probeWidget):
        self.titleLabel.setText(QCoreApplication.translate("probeWidget", u"Probing", None))
        self.ZProbeButton.setText(QCoreApplication.translate("probeWidget", u"Z Probe", None))
        self.zLabel.setText(QCoreApplication.translate("probeWidget", u"Sets Z=0 where the tool touches", None))
        self.GridProbeButton.setText(QCoreApplication.translate("probeWidget", u"Grid Probe", None))
        self.gridLabel.setText(QCoreApplication.translate("probeWidget", u"Load a file to probe its area", None))
        self.BacklashButton.setText(QCoreApplication.translate("probeWidget", u"Z Backlash", None))
        self.backlashLabel.setText(QCoreApplication.translate("probeWidget", u"Not measured", None))
        self.BackButton.setText(QCoreApplication.translate("probeWidget", u"Back (%BTN_CANCEL+1%)", None))
        pass
    # retranslateUi

