from io import BytesIO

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
