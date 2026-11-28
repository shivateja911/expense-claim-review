import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# Must be set before claimreviewer.config is imported: tests never touch real claims.
os.environ["CLAIMS_HOME"] = tempfile.mkdtemp(prefix="claims-test-")

import json

import pytest

from claimreviewer import config
from claimreviewer.policy_data import PolicyData


@pytest.fixture(scope="session")
def data():
    return PolicyData(config.DATA_DIR)


@pytest.fixture(scope="session")
def samples():
    return {c["id"]: c for c in json.loads((config.DATA_DIR / "claims.json").read_text())}


@pytest.fixture(scope="session")
def sample_facts():
    return json.loads((ROOT / "tests" / "sample_facts.json").read_text())
