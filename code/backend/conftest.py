"""Keep the test suite independent of the operator's model account."""
import pytest

import deepseek_provider


@pytest.fixture(autouse=True)
def isolated_model_config(monkeypatch, tmp_path):
    # Environment-only key mode limits editing, but does not prevent reading .env.
    # Provider tests opt in to local test doubles and their own temporary config.
    monkeypatch.setattr(deepseek_provider, 'ENV_FILE', tmp_path / 'model-test.env')
    for variable in ('DEEPSEEK_API_KEY', 'DEEPSEEK_MODEL', 'QIYU_KEY_MODE'):
        monkeypatch.delenv(variable, raising=False)
