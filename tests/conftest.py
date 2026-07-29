"""Pytest configuration: the ``--hw`` flag and the mocked-VISA fixture."""

import os
from unittest.mock import MagicMock, patch

import pytest

# The GUI tests need a Qt platform plugin that works without a display. Set
# before any Qt import so it is in place when pytest-qt builds the QApplication.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from rigol_dg952 import RigolDG952

MOCK_RESOURCE = "USB0::0x1AB1::0x0643::DG9MOCK::INSTR"


def pytest_addoption(parser):
    parser.addoption(
        "--hw",
        action="store_true",
        default=False,
        help="run tests that need a physical DG952 connected",
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--hw"):
        return
    skip_hw = pytest.mark.skip(reason="needs --hw and a physical DG952")
    for item in items:
        if "hw" in item.keywords:
            item.add_marker(skip_hw)


@pytest.fixture
def mock_resource():
    """A MagicMock standing in for the opened VISA resource."""
    resource = MagicMock()
    resource.query.return_value = "RIGOL TECHNOLOGIES,DG952,DG9MOCK,00.01.00"
    return resource


@pytest.fixture
def dg(mock_resource):
    """An opened RigolDG952 with the VISA layer mocked out."""
    with patch("rigol_dg952.driver.pyvisa.ResourceManager") as mock_rm:
        mock_rm.return_value.open_resource.return_value = mock_resource
        generator = RigolDG952(MOCK_RESOURCE)
        generator.open()
        yield generator


def last_write(dg_instance) -> str:
    """Return the most recent command written to the mocked resource."""
    return dg_instance._resource.write.call_args[0][0]


def all_writes(dg_instance) -> list[str]:
    """Return every command written to the mocked resource, in order."""
    return [call[0][0] for call in dg_instance._resource.write.call_args_list]
