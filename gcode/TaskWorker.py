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

# A single background thread that executes blocking Grbl operations (jogging, probing, homing, gcode checking...)
# one after the other, so that the GUI thread never waits for the machine.
# Results are delivered by calling the callbacks in the GUI thread.

import collections
import threading
import traceback

from PySide6.QtCore import QThread, Signal


class TaskWorker(QThread):

    _result = Signal(object, object)  # callback, value

    def __init__(self, parent=None):
        QThread.__init__(self, parent)
        self._queue = collections.deque()
        self._cond = threading.Condition()
        self._busy = False
        self._quit = False
        # the worker object lives in the GUI thread, so this connection is queued into the GUI thread
        self._result.connect(self._dispatch)
        self.start()

    def submit(self, fn, on_done=None, on_error=None, drop_if_busy=False):
        """Queues fn() for execution in the worker thread. on_done(result) or on_error(exception) are then called
        in the GUI thread. If drop_if_busy is True, the task is discarded (and False returned) if the worker is busy."""
        with self._cond:
            if self._quit:
                return False
            if drop_if_busy and self._busy:
                return False
            self._queue.append((fn, on_done, on_error))
            self._busy = True
            self._cond.notify()
        return True

    def is_busy(self):
        with self._cond:
            return self._busy

    def run(self):
        while True:
            with self._cond:
                while not self._queue and not self._quit:
                    self._busy = False
                    self._cond.wait()
                if self._quit:
                    self._busy = False
                    return
                fn, on_done, on_error = self._queue.popleft()
            try:
                result = fn()
            except Exception as e:
                traceback.print_exc()
                if on_error is not None:
                    self._result.emit(on_error, e)
            else:
                if on_done is not None:
                    self._result.emit(on_done, result)

    def _dispatch(self, callback, value):
        callback(value)

    def shutdown(self, timeout_ms=3000):
        with self._cond:
            self._quit = True
            self._queue.clear()
            self._cond.notify()
        self.wait(timeout_ms)
