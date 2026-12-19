import pytest


@pytest.fixture(autouse=True)
def own_cache(tmp_path_factory, monkeypatch):
    """Runs of pentimenti in the tests keep their base runs apart from the user's."""
    monkeypatch.setenv("PENTIMENTI_CACHE", str(tmp_path_factory.mktemp("cache")))
