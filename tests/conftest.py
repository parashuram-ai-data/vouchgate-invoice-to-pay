import pytest

from app.config import load_config
from app.contracts import Dataset
from app.generator import generate_dataset
from app.service import VouchGateService


@pytest.fixture(scope="session")
def config():
    return load_config()


@pytest.fixture(scope="session")
def dataset() -> Dataset:
    return generate_dataset(seed=42, n_invoices=300)


@pytest.fixture()
def service(dataset, config) -> VouchGateService:
    return VouchGateService(dataset, config.model_copy(deep=True))
