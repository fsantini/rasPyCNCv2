# rasPyCNCController - Grbl emulator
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

"""Exposes a GrblEmulator on a pseudo terminal, so that any serial program (e.g. raspyCNC.py -p /tmp/ttyGRBL)
can connect to it as if it were a real Grbl board."""

import os
import select
import threading
import time
import tty


class PtyLink:

    def __init__(self, emulator, linkPath=None):
        self.emulator = emulator
        self.linkPath = linkPath
        self.master = None
        self.slave = None
        self.slaveName = None
        self._thread = None
        self._quit = threading.Event()
        self._writeLock = threading.Lock()

    @property
    def connected(self):
        return self.master is not None

    @property
    def path(self):
        return self.linkPath or self.slaveName

    def open(self):
        if self.master is not None:
            return
        master, slave = os.openpty()
        tty.setraw(slave)  # no echo, no line editing: a clean 8 bit channel
        os.set_blocking(master, False)
        self.master, self.slave = master, slave
        self.slaveName = os.ttyname(slave)
        if self.linkPath:
            if os.path.lexists(self.linkPath):
                if not os.path.islink(self.linkPath):
                    raise OSError("%s exists and is not a symbolic link" % self.linkPath)
                os.remove(self.linkPath)
            os.symlink(self.slaveName, self.linkPath)
        self.emulator.set_output(self._write)
        self._quit.clear()
        self._thread = threading.Thread(target=self._readLoop, name="PtyLink", daemon=True)
        self._thread.start()

    def close(self):
        """Closes the pty: a program connected to it sees the device disappear (like an unplugged USB cable)"""
        if self.master is None:
            return
        self._quit.set()
        if self._thread is not None:
            self._thread.join(2)
            self._thread = None
        self.emulator.set_output(None)
        with self._writeLock:
            for fd in (self.master, self.slave):
                try:
                    os.close(fd)
                except OSError:
                    pass
            self.master = None
            self.slave = None
        if self.linkPath and os.path.islink(self.linkPath) and os.readlink(self.linkPath) == self.slaveName:
            os.remove(self.linkPath)

    def _write(self, data):
        with self._writeLock:
            if self.master is None:
                return
            view = memoryview(data)
            while view:
                try:
                    n = os.write(self.master, view)
                except BlockingIOError:
                    return  # nobody is reading: drop the data, like a serial line
                except OSError:
                    return
                view = view[n:]

    def _readLoop(self):
        while not self._quit.is_set():
            master = self.master
            if master is None:
                return
            try:
                r, _, _ = select.select([master], [], [], 0.2)
                if not r:
                    continue
                data = os.read(master, 4096)
            except BlockingIOError:
                continue
            except OSError:
                time.sleep(0.1)  # EIO: no program has the port open
                continue
            if data:
                self.emulator.receive(data)
