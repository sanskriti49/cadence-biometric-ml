from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import create_app

SECRET = "auth-regression-signing-key-for-local-tests"


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_logout_is_session_scoped_and_rejects_old_bearer():
    app = create_app(Settings(environment="test", jwt_secret_key=SECRET))
    with TestClient(app) as client:
        account = {"username": "logout-test", "password": "local-test-password-123"}
        assert client.post("/api/v1/auth/register", json=account).status_code == 201
        one, two = [client.post("/api/v1/auth/login", json=account).json()["access_token"] for _ in range(2)]
        path = "/api/v1/auth/me"
        assert client.get(path, headers=auth(one)).status_code == 200
        assert client.post("/api/v1/auth/logout", headers=auth(one)).status_code == 204
        assert client.get(path, headers=auth(one)).status_code == 401
        assert client.get(path, headers=auth(two)).status_code == 200
