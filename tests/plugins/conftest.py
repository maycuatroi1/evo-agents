import pytest

from tests.plugins.backends import make_root, remove_root


@pytest.fixture
def plugin_root(tmp_path):
    root = make_root(tmp_path)
    yield root
    remove_root(root)
