from __future__ import annotations

import runpy
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.mark.parametrize("name", ["mirai.py", "protobuf.py", "secdesc.py"])
def test_example(name: str) -> None:
    """Test that the examples that need no input file run, e.g. after a change of the API that they use."""
    runpy.run_path(str(EXAMPLES / name), run_name="__main__")
