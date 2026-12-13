from unittest.mock import patch

import pytest

from aimud.validator import core

from ._golden import RenderTrace
from ._migration_cases import Sample, validate_fixture


@pytest.fixture(scope="session", params=["micro", "handwritten"])
def captured_graph(request: pytest.FixtureRequest) -> tuple[Sample, RenderTrace]:
    render = RenderTrace()
    with patch.object(core, "search", render.capture):
        migration, report, view = validate_fixture(request.param)
    return (request.param, migration, report, view), render


@pytest.fixture(scope="session")
def migrated_graph(captured_graph: tuple[Sample, RenderTrace]) -> Sample:
    return captured_graph[0]
