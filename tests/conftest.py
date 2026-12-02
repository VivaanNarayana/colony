import os
import tempfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from colony.models import Grant, Scope
from colony.security import generate_keys, issue, token
from colony.server import create_app


def pytest_addoption(parser):
    parser.addoption("--legacy-batch-target", action="store_true",
                     help="Expect the installed evaluation target to expose single-file reads only.")


@pytest.fixture(scope="session")
def evaluation_tmp_root(tmp_path_factory):
    base = tmp_path_factory.getbasetemp()
    if os.name != "nt" or base.drive.lower() == "d:":
        yield base
    else:
        if not Path("D:/").is_dir():
            pytest.skip("Evaluation output requires a D: volume on Windows")
        with tempfile.TemporaryDirectory(prefix="colony-pytest-", dir="D:/") as scratch:
            yield Path(scratch)


@pytest.fixture
def evaluation_tmp_path(tmp_path, evaluation_tmp_root):
    if tmp_path.parent == evaluation_tmp_root:
        return tmp_path
    # pytest assigns a unique basename to each test, including parameterized cases.
    directory = evaluation_tmp_root / tmp_path.name
    directory.mkdir()
    return directory


@pytest.fixture
def team(tmp_path):
    admin = tmp_path / "admin"
    generate_keys(admin)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "build.py").write_text("TIMEOUT = 30\ndef build():\n    return True\n")
    app = create_app(tmp_path / "data", repo, admin / "issuer.pub")
    grant = Grant(
        member_id="a",
        name="Agent A",
        server="http://127.0.0.1:7331",
        expires_at=int(time.time()) + 3600,
        scopes=[Scope(namespace="team", push=True, pull=True)],
    )
    key = issue(admin / "issuer.pem", grant)
    return app, TestClient(app), repo, admin, key


def auth(key):
    return {"Authorization": f"Bearer {token(key)}"}
