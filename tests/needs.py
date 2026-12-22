"""What a test does when a tool or download it needs isn't here."""
from __future__ import annotations

import os
import sys
import unittest


def lacks(why: str):
    """A skip. But the Linux CI job installs everything, so there it is a failure: a broken setup step must not go green."""
    assert not (os.environ.get("CI") and sys.platform == "linux"), why
    raise unittest.SkipTest(why)
