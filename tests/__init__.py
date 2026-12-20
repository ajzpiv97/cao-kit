"""Tests. HOME is a scratch folder, so an install can never touch the real ``~/.claude``."""

import atexit
import os
import tempfile

_home = tempfile.TemporaryDirectory(prefix="caokit-test-home-")
atexit.register(_home.cleanup)
os.environ["HOME"] = _home.name
