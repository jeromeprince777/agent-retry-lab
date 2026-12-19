"""Smoke tests for package metadata and importability."""

import re

import agent_retry_lab

PEP440_SIMPLE_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.(?:dev|a|b|rc)\d+)?$")


def test_package_exposes_valid_version() -> None:
    assert isinstance(agent_retry_lab.__version__, str)
    assert PEP440_SIMPLE_RE.match(agent_retry_lab.__version__)
