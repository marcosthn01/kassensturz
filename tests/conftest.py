from datetime import date

import pytest

from kassensturz.db import Database
from kassensturz.engine.taxonomy import seed_categories

TODAY = date(2026, 11, 30)


@pytest.fixture
def db():
    database = Database(":memory:")
    seed_categories(database)
    yield database
    database.close()


@pytest.fixture
def demo_db(db):
    from kassensturz.demo import load_demo

    load_demo(db, TODAY)
    return db
