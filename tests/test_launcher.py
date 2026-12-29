from io import BytesIO

import pytest

from scripts import start_cadence


def test_proxy_waits_for_healthy_json(monkeypatch):
    replies = iter([b"loading", b'{"status":"starting"}', b'{"status":"ok"}'])

    def get(*args, **kwargs):
        response = BytesIO(next(replies))
        response.status = 200
        return response

    monkeypatch.setattr(start_cadence, "urlopen", get)
    monkeypatch.setattr(start_cadence.time, "sleep", lambda _: None)
    assert start_cadence.frontend_reaches_backend()


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    for name in start_cadence.GOOGLE_KEYS:
        monkeypatch.delenv(name, raising=False)

    def write(text):
        path = tmp_path / ".env"
        path.write_text(text, encoding="utf-8")
        return path

    return write


def test_google_keys_are_the_only_settings_read_from_env_file(env_file):
    path = env_file("# comment\nBBA_ORIGIN=https://localhost\nBBA_GOOGLE_CLIENT_ID=an-id\n"
                    "BBA_GOOGLE_CLIENT_SECRET = 'a=secret'\n")
    assert start_cadence.google_keys(path) == {
        "BBA_GOOGLE_CLIENT_ID": "an-id", "BBA_GOOGLE_CLIENT_SECRET": "a=secret"}


def test_admins_are_read_from_env_file(env_file, monkeypatch):
    monkeypatch.delenv("BBA_ADMIN_USERNAMES", raising=False)
    path = env_file("BBA_ADMIN_USERNAMES=ana,ben\nBBA_JWT_SECRET_KEY=unused\n")
    assert start_cadence.settings(("BBA_ADMIN_USERNAMES",), path) == {"BBA_ADMIN_USERNAMES": "ana,ben"}


def test_environment_wins_over_env_file(env_file, monkeypatch):
    monkeypatch.setenv("BBA_GOOGLE_CLIENT_ID", "from-shell")
    path = env_file("BBA_GOOGLE_CLIENT_ID=from-file\nBBA_GOOGLE_CLIENT_SECRET=secret\n")
    assert start_cadence.google_keys(path)["BBA_GOOGLE_CLIENT_ID"] == "from-shell"


def test_google_is_off_without_keys_and_refuses_half_a_pair(env_file, tmp_path):
    assert not any(start_cadence.google_keys(tmp_path / "missing").values())
    with pytest.raises(RuntimeError, match="BBA_GOOGLE_CLIENT_SECRET is empty"):
        start_cadence.google_keys(env_file("BBA_GOOGLE_CLIENT_ID=an-id\n"))


@pytest.mark.parametrize("reply, offered", [(b'{"google":true}', True), (b'{"google":false}', False)])
def test_running_api_says_whether_google_is_on(monkeypatch, reply, offered):
    monkeypatch.setattr(start_cadence, "urlopen", lambda *args, **kwargs: BytesIO(reply))
    assert start_cadence.backend_offers_google() is offered


def test_api_from_before_google_sign_in_is_recognised(monkeypatch):
    def missing(*args, **kwargs):
        raise OSError("404")

    monkeypatch.setattr(start_cadence, "urlopen", missing)
    assert start_cadence.backend_offers_google() is None
