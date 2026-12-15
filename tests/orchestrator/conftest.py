"""发行测试只用独立临时目录，不读写用户的签发密钥。"""

import pytest


@pytest.fixture(autouse=True)
def isolated_settlement_key(monkeypatch, tmp_path_factory):
    key = tmp_path_factory.mktemp("issuer") / "settlement.key"
    monkeypatch.setenv("AIMUD_SETTLEMENT_KEY_FILE", str(key))
