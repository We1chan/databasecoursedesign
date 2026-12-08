import pytest

from db_settings import backend_environment, connection_options


@pytest.fixture
def backend_db_options(monkeypatch):
    try:
        options = connection_options()
    except KeyError as missing:
        pytest.skip(f"设置 {missing.args[0]} 后运行真实 MySQL 测试")
    for key, value in backend_environment(options).items():
        monkeypatch.setenv(key, value)
    return options
