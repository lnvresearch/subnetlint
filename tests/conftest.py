import os

import pytest

HERE = os.path.dirname(__file__)
pytest_plugins = ["pytester"]


@pytest.fixture
def fixture_dir():
    return os.path.join(HERE, "fixtures")
