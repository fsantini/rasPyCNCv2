#!/bin/sh
# Generates the python UI modules from the resizable Qt Designer files
cd "$(dirname "$0")"
UIC=${UIC:-pyside6-uic}
$UIC -o JogWidget/jogWidget_ui.py JogWidget/jogWidget_expand.ui
$UIC -o pyFileList/filelist_ui.py pyFileList/filelist_expand.ui
$UIC -o ProbeWidget/probeWidget_ui.py ProbeWidget/probeWidget_expand.ui
$UIC -o RunWidget/runWidget_ui.py RunWidget/runWidget_expand.ui
$UIC -o splash_ui.py splash_expand.ui
