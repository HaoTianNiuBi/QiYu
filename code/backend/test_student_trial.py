import pytest

import main
import student_trial as trial
from test_memory import client


@pytest.mark.parametrize('key,expected', [
    ('bamboo', ['4月12日 17:00','4月18日 20:00','3人']),
    ('creek', ['5月13日 17:00','5月19日 20:00','4人'])])
def test_answers_cite_correction_original_and_team_limit(key, expected):
    sample = trial.prepare(key)
    assert [h['value'] for h in sample['hints']] == expected
    assert [h['document'] for h in sample['hints']] == [2, 0, 0]
    assert [h['revised'] for h in sample['hints']] == [True, False, False]


def test_trials_use_no_user_state_or_external_calls(client, monkeypatch):
    trial.samples.cache_clear()
    monkeypatch.setattr(main, 'db', lambda *a, **kw: pytest.fail('personal DB'))
    monkeypatch.setattr(main.deepseek, 'service_client', lambda *a, **kw: pytest.fail('network'))
    response = client.get('/api/trial/samples')
    assert response.status_code == 200 and len(response.json()) == 2
    assert client.post('/api/trial/samples', json={}).status_code == 405


def test_assisted_round_follows_text_not_cached_answers(monkeypatch):
    event, notes = trial.CASES['bamboo']
    changed = [(title, body.replace('4月12日', '4月14日')) for title, body in notes]
    monkeypatch.setitem(trial.CASES, 'bamboo', (event, changed))
    assert trial.prepare('bamboo')['hints'][0]['value'] == '4月14日 17:00'
