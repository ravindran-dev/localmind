"""Keep tests away from the user's live conversations, memory and prompt history.

The database and state paths are resolved when backend modules are imported, so
they have to be redirected here, before any test module loads.
"""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

_ROOT = Path(tempfile.mkdtemp(prefix="localmind-tests-"))
atexit.register(shutil.rmtree, _ROOT, ignore_errors=True)
os.environ["LOCALMIND_DB_PATH"] = str(_ROOT / "localmind.db")
os.environ["XDG_STATE_HOME"] = str(_ROOT / "state")
