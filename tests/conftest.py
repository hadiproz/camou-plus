import pytest
from fixture_server import FixtureServer

from camou_plus import Camoucat


@pytest.fixture(scope="session")
def origin():
    with FixtureServer() as server:
        yield server.origin


@pytest.fixture(scope="module")
def browser():
    with Camoucat(headless=True) as shared:
        yield shared
