import os
import sys
import tempfile
from pathlib import Path

# Never read the developer's real .env during tests: with real mail settings in it, the tests would send actual
# emails through the live account. The app calls load_dotenv() on import, so turn that into a no-op first.
import dotenv
dotenv.load_dotenv = lambda *args, **kwargs: False

# `app.py` builds a module-level app on import; keep its data out of the repo during tests.
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["STAFF_PIN"] = "000000"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
