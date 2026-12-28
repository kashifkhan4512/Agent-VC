import os
import tempfile

os.environ["VC_MODE"] = "demo"
os.environ["VC_DATA_DIR"] = tempfile.mkdtemp(prefix="vc-test-")

import pytest  # noqa: E402

from vc_agent import demo, pipelines  # noqa: E402
from vc_agent.core import db, repo  # noqa: E402


@pytest.fixture
def con():
    """Fresh demo data for each test."""
    demo.reset()
    c = db.connect()
    yield c
    c.close()


@pytest.fixture
def scanned(con):
    pipelines.scan_inbox(con)
    return con


@pytest.fixture
def volt(scanned):
    return repo.find_company(scanned, "SynthVolt")["id"]
