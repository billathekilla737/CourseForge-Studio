"""Shared by every test: one temporary folder, gone when the run ends.

Many tests make a folder with tempfile.mkdtemp and leave it. A few hundred of
those a run, some holding invented student work, used to pile up in the
computer's temp folder.
"""
import atexit
import shutil
import tempfile

_run = tempfile.mkdtemp(prefix="cft")
tempfile.tempdir = _run
atexit.register(shutil.rmtree, _run, True)
