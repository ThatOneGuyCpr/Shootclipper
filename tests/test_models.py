"""Picking the newest Claude model, and falling back when it turns a request down."""
import json

import pytest

from clipper import config, llm, models
from clipper.api import Api

LISTED = [("claude-sonnet-5-7", "2027-02-01T00:00:00Z"), ("claude-sonnet-6-0", "2027-02-01T00:00:00Z"),
          ("claude-sonnet-5-6", "2026-12-21T00:00:00Z"), ("claude-haiku-5-5", "2026-10-01T00:00:00Z"),
          ("claude-opus-5-10", "2027-02-01T00:00:00Z"), ("claude-fable-5-2", "2026-12-01T00:00:00Z")]
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(models, "_chosen", set())
    models._path().unlink(missing_ok=True)
    yield
    models._path().unlink(missing_ok=True)


def ask(model):
    return llm.structured(llm.client(), model=model, schema=SCHEMA,
                          messages=[{"role": "user", "content": "hi"}])


def test_a_new_version_is_picked_up_but_a_big_jump_waits(cfg, claude, log):
    assert models.main(cfg) == "claude-sonnet-5-6" and models.small(cfg) == "claude-haiku-5-5"
    claude.models = LISTED
    assert models.refresh(cfg, log)
    assert models.main(cfg) == "claude-sonnet-5-7"              # not 6.0
    assert models.newest("opus") == "claude-opus-5-10"          # 10 is newer than 6
    assert "Sonnet 5.7 is out" in log.text() and "Opus" not in log.text()
    assert not models.refresh(cfg, log)                         # once a day
    assert models.price("claude-sonnet-5-7") == (2.0, 10.0)
    assert models.main(dict(cfg, model="claude-sonnet-5-5")) == "claude-sonnet-5-5"


@pytest.mark.parametrize("status,message", [(404, "model: claude-sonnet-5-7 not found"),
                                            (400, "output_config.format is not supported")])
def test_a_model_that_turns_requests_down_is_dropped(cfg, claude, status, message):
    claude.models = LISTED
    models.refresh(cfg)
    claude.on_request = lambda b: ("__error__", status, message) if b["model"] == "claude-sonnet-5-7" \
        else ({"ok": True}, "end_turn")
    assert ask(models.main(cfg))[0] == {"ok": True}
    assert [b["model"] for b in claude.requests] == ["claude-sonnet-5-7", "claude-sonnet-5-6"]
    assert models.main(cfg) == "claude-sonnet-5-6"
    # An app update gives it another chance.
    state = json.loads(models._path().read_text())
    models._path().write_text(json.dumps(dict(state, built_for={"sonnet": "older"})))
    assert models.main(cfg) == "claude-sonnet-5-7"


def test_no_credit_isnt_blamed_on_the_model(cfg, claude):
    claude.on_request = lambda b: ("__error__", 400, "Your credit balance is too low")
    with pytest.raises(RuntimeError, match="credit has run out"):
        ask(models.main(cfg))
    assert len(claude.requests) == 1 and models.main(cfg) == "claude-sonnet-5-6"


def test_a_model_you_chose_yourself_is_never_swapped(cfg, claude):
    claude.on_request = lambda b: ("__error__", 404, "model: claude-opus-5-5 not found")
    with pytest.raises(RuntimeError, match="isn't available on this key"):
        ask(models.main(dict(cfg, model="claude-opus-5-5")))
    assert len(claude.requests) == 1


def test_old_settings_move_to_newest(cfg):
    config.save(dict(cfg, model="claude-opus-5-5", screen_model="claude-haiku-5-5", config_version=3))
    new = config.load()
    assert (new["model"], new["screen_model"]) == ("auto-opus", "auto-haiku")
    config.save(dict(new, model="claude-sonnet-5-5"))           # chosen later, on purpose: kept
    assert config.load()["model"] == "claude-sonnet-5-5"
    values = [o[0] for o in Api().get_state()["data"]["models"]]
    assert values[:2] == ["auto-sonnet", "auto-opus"] and "claude-haiku-5-5" not in values
