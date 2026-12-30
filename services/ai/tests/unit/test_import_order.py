"""Extensions and their tests may import any part of the service first."""

import subprocess
import sys
from pathlib import Path

import pytest

SERVICE_ROOT = Path(__file__).parents[2]


@pytest.mark.unit
@pytest.mark.parametrize("module", ["datetime_utils", "db", "tools"])
def test_module_can_be_imported_first(module):
    result = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        cwd=SERVICE_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
