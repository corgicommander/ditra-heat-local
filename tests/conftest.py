import pytest

from custom_components.ditra_heat_local.cert import ensure_certificate


@pytest.fixture(scope="session")
def certificate(tmp_path_factory):
    return ensure_certificate(tmp_path_factory.mktemp("cert") / "made")
