# -*- coding: utf-8 -*-
"""
runner.py - QCT TUFLOW Manager: runs a TUFLOW batch file in the background
and streams its output (and the TUFLOW .tlf log as it grows) line by line.
"""

import logging
import os
# subprocess starts the user's TUFLOW run (list form, no shell).
import subprocess  # nosec B404
import threading
import time

from qgis.PyQt.QtCore import QThread, pyqtSignal

_LOG = logging.getLogger(__name__)


class TuflowRunner(QThread):
    """
    Runs a TUFLOW .bat file and streams output into the log panel.

    Architecture:
    - bat stdout  : only wrapper echo lines (TUFLOW does not write here)
    - .tlf file   : all real TUFLOW output — we tail this file live

    The .tlf is opened in BINARY mode so fh.seek/tell are always byte-accurate
    on Windows (avoids the CR+LF vs LF character-vs-byte mismatch).
    """
    line = pyqtSignal(str)
    done = pyqtSignal(int)

    def __init__(self, bat, tlf_path=None):
        super().__init__()
        self.bat = bat
        self.tlf_path = tlf_path
        self._proc = None
        self._stop_flag = False

    def run(self):
        self._stop_flag = False
        cwd = os.path.dirname(self.bat)

        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        # List form, no shell: on Windows cmd.exe runs the batch file the
        # plugin wrote; elsewhere sh runs it.
        if os.name == "nt":
            args = [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", self.bat]
        else:
            args = ["/bin/sh", self.bat]
        try:
            self._proc = subprocess.Popen(  # nosec B603
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                cwd=cwd,
                **kwargs
            )
        except Exception as e:
            self.line.emit(f"ERROR launching bat: {e}")
            self.done.emit(1)
            return

        # Thread: drain bat stdout (wrapper echo lines only)
        bat_lines = []

        def _read_bat():
            try:
                for ln in self._proc.stdout:
                    bat_lines.append(ln.rstrip("\r\n"))
            except Exception:
                _LOG.debug("Ignored error", exc_info=True)
        threading.Thread(target=_read_bat, daemon=True).start()

        # .tlf tailing — wait for TUFLOW to create it, then tail in binary mode
        # so byte positions are exact on Windows.
        tlf_pos = 0        # byte position in .tlf
        tlf_ready = False    # True once the file appears and has content
        waited = 0.0      # seconds waiting for .tlf to appear

        # Track lines already emitted from bat stdout to suppress duplicates
        # (TUFLOW echoes TCF commands to both stdout-of-bat AND the .tlf)
        bat_emitted = set()

        while self._proc.poll() is None and not self._stop_flag:
            # Emit bat lines — but don't duplicate what the .tlf already shows
            while bat_lines:
                ln = bat_lines.pop(0)
                # Only emit short echo/wrapper lines; skip TUFLOW detail lines
                # (those come via the .tlf anyway)
                if ln and len(ln) < 200:
                    bat_emitted.add(ln.strip())
                    self.line.emit(ln)

            # Tail .tlf
            if self.tlf_path:
                if not tlf_ready:
                    if os.path.isfile(self.tlf_path) and os.path.getsize(self.tlf_path) > 0:
                        tlf_ready = True
                        tlf_pos = 0
                    else:
                        waited += 0.25
                        if waited > 45:
                            tlf_ready = True   # give up waiting

                if tlf_ready and os.path.isfile(self.tlf_path):
                    try:
                        # Binary open — seek/tell are byte-exact on all platforms
                        with open(self.tlf_path, "rb") as fh:
                            fh.seek(tlf_pos)
                            raw = fh.read(131072)   # 128 KB max per poll
                            tlf_pos = fh.tell()
                        if raw:
                            # Decode: TUFLOW writes ASCII/UTF-8
                            text = raw.decode("utf-8", errors="replace")
                            for ln in text.splitlines():
                                stripped = ln.strip()
                                # Skip blank lines and lines we already emitted from bat
                                if stripped and stripped not in bat_emitted:
                                    self.line.emit(stripped)
                    except Exception:
                        _LOG.debug("Ignored error", exc_info=True)

            time.sleep(0.25)

        # Process ended — drain remaining bat lines
        time.sleep(0.5)   # let bat_thread flush
        while bat_lines:
            ln = bat_lines.pop(0)
            if ln and ln.strip() not in bat_emitted:
                self.line.emit(ln)

        # Drain any remaining .tlf content
        if self.tlf_path and tlf_ready and os.path.isfile(self.tlf_path):
            try:
                with open(self.tlf_path, "rb") as fh:
                    fh.seek(tlf_pos)
                    raw = fh.read()
                if raw:
                    for ln in raw.decode("utf-8", errors="replace").splitlines():
                        stripped = ln.strip()
                        if stripped and stripped not in bat_emitted:
                            self.line.emit(stripped)
            except Exception:
                _LOG.debug("Ignored error", exc_info=True)

        ret = self._proc.returncode if self._proc.returncode is not None else 1
        self.done.emit(ret)

    def stop(self):
        self._stop_flag = True
        if self._proc:
            try:
                if os.name == "nt":
                    # Stops the run this tool started (and its child processes).
                    subprocess.call(  # nosec B603 B607
                        ["taskkill", "/F", "/T", "/PID", str(self._proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                else:
                    self._proc.terminate()
            except Exception:
                _LOG.debug("Ignored error", exc_info=True)
