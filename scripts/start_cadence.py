"""Launch Cadence locally (Windows, macOS or Linux).

Creates a password-protected PostgreSQL cluster under study-private/local-runtime
on first run, applies migrations, installs frontend packages if needed, then
runs the API on 127.0.0.1:8019 and the web app on http://localhost:5193/app.
Secrets are generated once and kept in study-private/local-runtime/secrets.json.
Only the Google sign-in keys and BBA_ADMIN_USERNAMES are read from .env; the rest of that file is for Docker.
"""
import argparse
from base64 import urlsafe_b64encode
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "study-private/local-runtime"
WINDOWS = os.name == "nt"
GOOGLE_KEYS = ("BBA_GOOGLE_CLIENT_ID", "BBA_GOOGLE_CLIENT_SECRET")


def tool(binaries, name):
    return binaries / (name + ".exe" if WINDOWS else name)


def postgres_bin():
    configured = os.getenv("CADENCE_PG_BIN")
    if configured:
        return Path(configured)
    command = shutil.which("pg_ctl")
    if command:
        return Path(command).parent
    roots = ([Path(os.getenv("ProgramFiles", "C:/Program Files")) / "PostgreSQL"] if WINDOWS else
             [Path("/usr/lib/postgresql"), Path("/opt/homebrew/opt"), Path("/usr/local/opt"),
              Path("/Applications/Postgres.app/Contents/Versions")])
    for root in roots:
        for version in sorted(root.glob("*"), reverse=True):
            if tool(version / "bin", "pg_ctl").is_file():
                return version / "bin"
    raise RuntimeError("Install PostgreSQL or set CADENCE_PG_BIN to its bin directory.")


def local_secrets():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    path = RUNTIME / "secrets.json"
    if not path.exists():
        if (RUNTIME / "postgres/PG_VERSION").exists():
            raise RuntimeError("Restore the local runtime secrets.json for the existing database.")
        with path.open("x", encoding="utf-8") as stream:
            json.dump({"database": secrets.token_hex(24), "jwt": secrets.token_hex(32),
                       "profile": urlsafe_b64encode(secrets.token_bytes(32)).decode()}, stream)
    return json.loads(path.read_text(encoding="utf-8"))


def settings(names, path):
    """These settings from the environment, else from the file. No other line of it is used."""
    saved = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, found, value = line.partition("=")
            if found and name.strip() in names:
                saved[name.strip()] = value.strip().strip("\"'")
    return {name: os.environ.get(name, "").strip() or saved.get(name, "") for name in names}


def google_keys(path=ROOT / ".env"):
    """The Google keys. They work only as a pair."""
    keys = settings(GOOGLE_KEYS, path)
    missing = [name for name, value in keys.items() if not value]
    if len(missing) == 1:
        raise RuntimeError(f"Google sign-in needs both keys. {missing[0]} is empty.")
    return keys


def start_database(credentials, port):
    binaries = postgres_bin()
    data = RUNTIME / "postgres"
    if not (data / "PG_VERSION").exists():
        password_file = RUNTIME / "init-password"
        with password_file.open("x", encoding="ascii") as stream:
            stream.write(credentials["database"] + "\n")
        try:
            subprocess.run([tool(binaries, "initdb"), "-D", data, "-U", "postgres",
                            "-A", "scram-sha-256", "--pwfile", password_file,
                            "--no-locale", "-E", "UTF8"], check=True)
        finally:
            password_file.unlink()
    control = [tool(binaries, "pg_ctl"), "-D", data]
    running = subprocess.run([*control, "status"], stdout=subprocess.DEVNULL).returncode == 0
    if not running:
        subprocess.run([*control, "-l", RUNTIME / "postgres.log", "-o",
                        f"-h 127.0.0.1 -p {port}", "-w", "start"], check=True)
    connection = [tool(binaries, "psql"), "-X", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1",
                  "-p", str(port), "-U", "postgres", "-d", "postgres", "-q", "-w"]
    for migration in sorted((ROOT / "db/migrations").glob("*.sql")):
        subprocess.run([*connection, "-f", migration], check=True,
                       env={**os.environ, "PGPASSWORD": credentials["database"],
                            "PGOPTIONS": "-c client_min_messages=warning"})


def wait_until_ready(url, process):
    for _ in range(60):
        if process.poll() is not None:
            raise RuntimeError(f"Process exited while starting {url}")
        try:
            with urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return
        except (OSError, URLError):
            time.sleep(.5)
    raise RuntimeError(f"Timed out waiting for {url}")


def listening(port):
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def existing_frontend():
    try:
        with urlopen("http://127.0.0.1:5193/src/main.jsx", timeout=2) as response:
            source = response.read(100_000).decode("utf-8")
        expected = (ROOT / "frontend/src/main.jsx").as_posix()
        return "BrowserRouter" in source and "/src/App.jsx" in source and expected in source
    except (OSError, UnicodeError):
        return False


def existing_backend():
    try:
        with urlopen("http://127.0.0.1:8019/health/ready", timeout=2) as response:
            health = json.load(response)
        with urlopen("http://127.0.0.1:8019/openapi.json", timeout=3) as response:
            schema = json.load(response)
        with urlopen("http://127.0.0.1:8019/api/v1/health", timeout=2) as response:
            has_dpop_nonce = bool(response.headers.get("DPoP-Nonce"))
        return health.get("status") == "ok" and "/api/v1/cadence/reports" in schema.get("paths", {}) and has_dpop_nonce
    except (OSError, ValueError):
        return False


def backend_offers_google():
    """True or False, or None when the running API is too old to say."""
    try:
        with urlopen("http://127.0.0.1:8019/api/v1/auth/methods", timeout=2) as response:
            return json.load(response).get("google") is True
    except (OSError, ValueError):
        return None


def frontend_reaches_backend():
    for attempt in range(10):
        try:
            with urlopen("http://127.0.0.1:5193/api/v1/health/ready", timeout=3) as response:
                body = json.load(response)
                if response.status == 200 and isinstance(body, dict) and body.get("status") == "ok":
                    return True
        except (OSError, ValueError):
            pass
        if attempt < 9:
            time.sleep(0.5)
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Start services, verify readiness, then exit")
    args = parser.parse_args()
    os.chdir(ROOT)
    try:
        import fastapi, psycopg, torch, uvicorn, webauthn
    except ImportError as error:
        raise RuntimeError("Install the Python packages from requirements.txt first.") from error
    frontend_running = listening(5193)
    backend_running = listening(8019)
    if frontend_running and not existing_frontend():
        raise RuntimeError("Port 5193 is in use by another service. Stop it before starting Cadence.")
    if backend_running and not existing_backend():
        raise RuntimeError("Port 8019 is in use, but it is not a ready Cadence API. Stop it before starting Cadence.")
    google = google_keys()
    admins = settings(("BBA_ADMIN_USERNAMES",), ROOT / ".env")
    if backend_running and backend_offers_google() is not all(google.values()):
        raise RuntimeError("Cadence is already running with older code or settings. "
                           "Press Ctrl+C in its window, then run this command again.")
    credentials = local_secrets()
    port = 55441
    start_database(credentials, port)
    if not Path("frontend/node_modules/vite/bin/vite.js").is_file():
        subprocess.run(["npm.cmd" if WINDOWS else "npm", "--prefix", "frontend", "ci"], check=True)
    origin = "http://localhost:5193"
    api = "http://127.0.0.1:8019"
    environment = {**os.environ, "BBA_DATABASE_URL":
                   f"postgresql://postgres:{credentials['database']}@127.0.0.1:{port}/postgres",
                   "BBA_ORIGIN": origin, "BBA_CORS_ORIGINS": origin,
                   "BBA_JWT_SECRET_KEY": credentials["jwt"], "BBA_PROFILE_KEY": credentials["profile"],
                   "BBA_API_ORIGIN": origin, "VITE_API_BASE_URL": "/api/v1", **google, **admins}
    environment.setdefault("OMP_NUM_THREADS", "1")
    processes = []
    try:
        if not backend_running:
            processes.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.app.main:app",
                                            "--host", "127.0.0.1", "--port", "8019"], env=environment))
            wait_until_ready(f"{api}/health/ready", processes[-1])
        if not frontend_running:
            processes.append(subprocess.Popen(["node", "node_modules/vite/bin/vite.js", "--host", "127.0.0.1",
                                            "--port", "5193", "--strictPort"], cwd=ROOT / "frontend",
                                           env=environment))
            wait_until_ready("http://127.0.0.1:5193", processes[-1])
        if not frontend_reaches_backend():
            message = ("The existing frontend cannot reach the Cadence API. Stop that frontend and run this command again."
                       if frontend_running else "The frontend could not reach the Cadence API.")
            raise RuntimeError(message)
        print(f"Cadence is ready at {origin}/app", flush=True)
        print(f"Google sign-in is {'on' if all(google.values()) else 'off (no keys in .env)'}.", flush=True)
        if not processes:
            print("Cadence was already running.", flush=True)
            return
        if not args.check:
            while all(process.poll() is None for process in processes):
                time.sleep(.5)
            raise RuntimeError("A Cadence service exited unexpectedly.")
    except KeyboardInterrupt:
        pass
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
