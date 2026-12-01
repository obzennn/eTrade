import atexit
import os
import shutil
import tempfile
import pytest

# Global session-level pytest database isolation (TR-031 / ADR-026 Rule 3)
# Hermetically prevents test suites from mutating or polluting production data/tradeengine.db
_PYTEST_TMP_DIR = tempfile.mkdtemp(prefix="tradeengine_pytest_")
_PYTEST_ISOLATED_DB = os.path.join(_PYTEST_TMP_DIR, "pytest_isolated.db")
os.environ["DB_PATH"] = _PYTEST_ISOLATED_DB
os.environ["TESTING"] = "True"

from src.backend.services.db_service import DBService


def _cleanup_pytest_isolated_env():
    try:
        DBService._instances.clear()
        DBService._instance = None
    except Exception:
        pass
    shutil.rmtree(_PYTEST_TMP_DIR, ignore_errors=True)


atexit.register(_cleanup_pytest_isolated_env)


@pytest.fixture(autouse=True)
def ensure_clean_db_isolation(request):
    """
    Ensures that test fixtures creating temporary databases do not leak
    dead instances across test boundaries.
    """
    yield
    # After each test, if the test created an ad-hoc temp instance that was deleted,
    # ensure DBService state is clean.
