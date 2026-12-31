#!/bin/sh
# Generates the python UI modules from the fixed-size (480x320) Qt Designer files
cd "$(dirname "$0")"
UIC=${UIC:-pyside6-uic}
$UIC -o JogWidget/jogWidget_ui.py JogWidget/jogWidget.ui
$UIC -o pyFileList/filelist_ui.py pyFileList/filelist.ui
$UIC -o ProbeWidget/probeWidget_ui.py ProbeWidget/probeWidget.ui
$UIC -o RunWidget/runWidget_ui.py RunWidget/runWidget.ui
$UIC -o splash_ui.py splash.ui
