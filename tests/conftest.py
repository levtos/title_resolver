"""Enable local custom-component discovery."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Use the integration under test."""
