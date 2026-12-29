# Cadence

**Your password proves who signed in. Cadence checks who is still there.**

[**Try the live demo →**](https://cadence-demo.duckdns.org)

![The Cadence home page](docs/images/home.png)

## What is it?

You sign in and walk away from your desk. Someone else sits down. Most apps can't tell.

Cadence can notice. It learns **how** you type and move your mouse, and keeps checking while you work. If the rhythm stops looking like you, or nobody has been there for a while, it locks and asks for your passkey (your fingerprint, face or PIN).

It looks only at timing and movement. **What you type is never used to recognise you.**

## How it works

```mermaid
flowchart TB
    A["Create a passkey,<br/>then type for<br/>2 minutes"] --> D["Work as usual"]
    D -->|"Every 15 seconds"| E{"Looks<br/>like you?"}
    E -->|Yes| D
    E -->|"No, several times"| F["Locked"]
    D -->|"Quiet for 10 minutes"| F
    F -->|"Your passkey"| D
```

One odd check won't lock you out. It usually takes three before Cadence asks.

## What you can do

- **Write a protected note.** Every save needs your passkey.
- **Lock it yourself**, or sign out on every device at once.
- **Sign in with a password or Google**, and reset a forgotten password with your passkey.
- **Change your password** with a 6-digit code from an authenticator app plus your passkey.
- **See your check history**, and report a lock that was wrong.
- **Delete your rhythm or your whole account** whenever you like.

![The lock screen](docs/images/locked.png)

## System architecture

```mermaid
flowchart TB
    subgraph browser["Your browser"]
        UI["React app"]
        CAP["Rhythm capture<br/>timing only"]
        KEY["Session key<br/>can't be exported"]
    end

    subgraph server["Server, in Docker"]
        PROXY["Nginx proxy"]
        WEB["Web files"]
        API["FastAPI backend<br/>accounts, passkeys, locks"]
        ML["PyTorch model<br/>scores each check"]
        DB[("PostgreSQL<br/>encrypted rhythms")]
        JOB["Hourly cleanup"]
    end

    GOOGLE["Google sign-in<br/>optional"]

    CAP --> UI
    KEY -->|"signs every request"| UI
    UI -->|HTTPS| PROXY
    PROXY --> WEB
    PROXY --> API
    API <--> ML
    API <--> DB
    JOB --> DB
    API <--> GOOGLE
```

### What happens in one check

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as API
    participant M as Model
    participant D as Database
    B->>A: Ask for a one-time ticket
    A-->>B: Ticket
    Note over B: 15 seconds of typing and mouse timing
    B->>A: Timing + ticket, signed with the session key
    A->>A: Is it a replay or a script?
    A->>D: Get your encrypted rhythm
    A->>M: Compare the two
    M-->>A: Score
    A->>D: Save the result, not the raw timing
    A-->>B: Carry on, or lock
```

## How it stays safe

| If someone… | Cadence… |
|---|---|
| sits down at your open session | notices the different rhythm and asks for your passkey |
| copies your session token | refuses it, because the matching key never leaves your browser ([DPoP](https://datatracker.ietf.org/doc/html/rfc9449)) |
| replays a recording of your typing | compares it with earlier samples to catch the copy |
| knows your password | still needs your passkey to save, and your authenticator code as well to change the password |

It isn't perfect. It can miss someone, especially if they type very little or imitate you well, and it can lock you by mistake. The [threat model](docs/THREAT_MODEL.md) lists what it does and doesn't stop.

## How well does it work?

On a public dataset of people the model wasn't trained on:

| | Result |
|---|---|
| People who could set up a rhythm | 14 of 16 |
| Owners locked by mistake | 0 of 14 |
| Simulated takeovers caught | 152 of 182 (84%), typically in about a minute of steady use |

Across all three groups we measured, 1 of 38 owners was locked by mistake. These takeovers were simulated from recorded data. Accuracy with real users in a browser isn't known yet. The [full evaluation](docs/ML_EVALUATION.md) has the method, the limits and the slower cases.

## Run it on your computer

You need Python 3.12+, Node.js 20+, PostgreSQL installed, and a browser that supports passkeys.

```bash
git clone https://github.com/sanskriti49/cadence-biometric-ml.git
cd cadence-biometric-ml
python -m venv .venv
source .venv/bin/activate          # Windows Git Bash: source .venv/Scripts/activate
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch
python -m pip install -r requirements.txt
python scripts/start_cadence.py
```

Then open <http://localhost:5193>. The script sets up its own private database for you.

To put it on a real server, follow the [deployment guide](docs/DEPLOYMENT.md) or the [Azure guide](docs/DEPLOY_AZURE.md).

## Run the tests

```bash
python -m pytest -q
npm --prefix frontend test
```

Database and browser tests need a little setup. See the [development notes](docs/DEVELOPMENT.md).

## Built with

**Frontend:** React, Vite, GSAP · **Backend:** Python, FastAPI, PostgreSQL · **ML:** PyTorch (a small Conv1D + BiGRU network) · **Security:** WebAuthn passkeys, DPoP, Argon2id · **Hosting:** Docker, Nginx, Azure

## Find your way around

| Folder | What's inside |
|---|---|
| `frontend/` | The React app |
| `backend/` | The API |
| `ml/cadence/` | Learning and scoring a rhythm, and spotting fakes |
| `models/browser-human-kmt/` | The trained model Cadence uses |
| `db/migrations/` | Database tables |
| `research/` | Training and evaluation |
| `docs/` | The details: [architecture](docs/ARCHITECTURE.md), [threat model](docs/THREAT_MODEL.md), [anti-spoofing](docs/ANTI_SPOOFING.md), [evaluation](docs/ML_EVALUATION.md) |
