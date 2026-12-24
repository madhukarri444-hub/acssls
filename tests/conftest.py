from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from acssls.database import Database  # noqa: E402
from acssls.sample_data import generate_sample_dataset  # noqa: E402


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    return Database(tmp_path / "test_acssls.db")


@pytest.fixture(scope="session")
def sample_db(tmp_path_factory: pytest.TempPathFactory) -> tuple[Database, list[str]]:
    """Read-only shared sample dataset; tests that mutate state must use fresh_sample_db."""
    path = tmp_path_factory.mktemp("sample") / "sample_acssls.db"
    database = Database(path)
    ids = generate_sample_dataset(database)
    return database, ids


@pytest.fixture()
def fresh_sample_db(tmp_path: Path) -> tuple[Database, list[str]]:
    database = Database(tmp_path / "fresh_sample.db")
    ids = generate_sample_dataset(database)
    return database, ids
