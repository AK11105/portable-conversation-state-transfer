from pathlib import Path

import pytest

from pcst.bench.scenario import load_scenario

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def scenario():
    return load_scenario(ROOT / "scenarios" / "dev" / "dev01_payment_retries.yaml")


@pytest.fixture
def scenarios_root():
    return ROOT / "scenarios"
