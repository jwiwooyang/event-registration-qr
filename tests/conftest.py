import os
import sys
import tempfile
from pathlib import Path

# `app.py` builds a module-level app on import; keep its data out of the repo during tests.
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["STAFF_PIN"] = "000000"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
