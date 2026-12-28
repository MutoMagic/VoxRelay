"""Development-only controls for the running VoxRelay terminal."""

import sys

__all__ = ["Channel"]

if sys.platform == "win32":
    from multiprocessing.connection import PipeConnection as Channel
else:
    from multiprocessing.connection import Connection as Channel
