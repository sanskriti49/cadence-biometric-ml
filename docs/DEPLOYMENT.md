# Deploying Cadence

Cadence runs as one Docker Compose stack on one Linux server: PostgreSQL, the API, the web app, an hourly cleanup job, and a TLS proxy. Only the proxy is reachable from outside.

It needs a long-running server. Static or serverless hosts (Vercel, Netlify, GitHub Pages) can't run the API, the model and the database.

Using Azure student credit? Follow [Deploying on Azure for Students](DEPLOY_AZURE.md), which covers the server, a free web address and costs.

## What you need

- An x86-64 Ubuntu 24.04 server with 2 CPUs and 4 GB of memory, with Docker Engine and the Compose plugin installed.
- A domain name pointing at the server. Passkeys need HTTPS and a real name, not an IP address.
- Ports 80 and 443 open. Keep every other port except SSH closed.

**Choose the domain carefully.** Every passkey is tied to it. If the domain changes later, existing passkeys stop working.

## 1. Get the code

```bash
git clone https://github.com/sanskriti49/cadence-biometric-ml.git cadence
cd cadence
```

## 2. Get a certificate

```bash
sudo apt-get install -y certbot
sudo certbot certonly --standalone -d cadence.example.com
```

Run this before starting Cadence, because certbot needs port 80.

## 3. Write the configuration

Replace the domain on the first line. The secrets are generated on the server and never leave it.

```bash
DOMAIN=cadence.example.com
umask 077
cat > .env <<EOF
BBA_ORIGIN=https://$DOMAIN
BBA_CORS_ORIGINS=https://$DOMAIN
BBA_TLS_CERT_PATH=/etc/letsencrypt/live/$DOMAIN/fullchain.pem
BBA_TLS_KEY_PATH=/etc/letsencrypt/live/$DOMAIN/privkey.pem
POSTGRES_USER=cadence
POSTGRES_DB=cadence
POSTGRES_PASSWORD=$(openssl rand -hex 32)
BBA_JWT_SECRET_KEY=$(openssl rand -hex 48)
BBA_PROFILE_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
EOF
```

Store a copy of `.env` somewhere safe and private, separate from the database backups. Without `BBA_PROFILE_KEY`, no saved rhythm or note can be opened and everyone has to set up again.

Leave `BBA_RESEARCH_MODE` off. It shows exact scores, which would help an intruder tune their typing.

## 4. Start it

```bash
sudo docker compose up --build -d
sudo docker compose ps -a
```

`migrate` should show `Exited (0)`. `db`, `backend`, `frontend` and `proxy` should show `healthy`, and `prune` should show `Up`.

## 5. Check it

```bash
curl -s https://cadence.example.com/health/ready
```

This should report `"status":"ok"` and `"database":"ok"`. Then, in a browser:

1. Create an account and a passkey, and teach it your rhythm.
2. Write for a few minutes. You should not be locked out.
3. Hand the keyboard to someone else. Note whether, and how quickly, the session locks.
4. Unlock with your passkey.

## Keep it running

**Renew the certificate.** Certbot renews on its own, but the proxy must release port 80 and then load the new file:

```bash
sudo certbot reconfigure --cert-name cadence.example.com \
  --pre-hook "docker compose --project-directory $PWD stop proxy" \
  --post-hook "docker compose --project-directory $PWD up -d --force-recreate --no-deps proxy"
```

**Back up the database** daily, and copy the file off the server:

```bash
sudo docker compose exec -T db pg_dump -U cadence cadence | gzip > cadence-$(date +%F).sql.gz
```

**People can delete their own account.** It leaves the database at once, but not the backups you already made. Delete old backups regularly, and if you ever restore one, remove accounts that were deleted after it was made.

**Update** (migrations run automatically; take a backup first):

```bash
git pull
sudo docker compose up --build -d
```

Each file in `db/migrations` runs once and is remembered in the `schema_migrations` table.

**Updating from a version before encrypted notes?** Notes used to be stored as plain text. They are encrypted when the new version first starts, but older backups still contain them, so delete those backups once you have a new one.

**Look at problems:** `sudo docker compose logs --tail 100 backend`

**Replace `BBA_PROFILE_KEY`** if it may have leaked. Take a backup first.

1. Make a new key with `openssl rand -base64 32 | tr '+/' '-_'`. In `.env`, put it first and keep the old one after a comma: `BBA_PROFILE_KEY=new-key,old-key`. Then run `sudo docker compose up -d`.
2. Encrypt everything again with the new key. People can keep working.

   ```bash
   sudo docker compose exec backend python -m backend.app.rotate_key
   ```

3. If that finished without an error, remove the comma and the old key, and run `sudo docker compose up -d` again. Keep the old key for as long as you keep backups made with it.

**Floods of sign-ups or sign-ins** are limited per address in `proxy/nginx.conf`: 30 sign-ups a minute, and 2 sign-in requests a second, with room for short bursts. If another proxy or CDN sits in front of Cadence, every visitor looks like one address, so set nginx's `real_ip_header` first.

## Common mistakes

| Symptom | Cause |
|---|---|
| Passkey creation fails | `BBA_ORIGIN` is not exactly what the address bar shows, including any port |
| Every request returns 401 | The device clock is more than 5 minutes wrong, or `BBA_API_ORIGIN` is set when it should be empty |
| Backend can't sign in to the database | `POSTGRES_PASSWORD` was changed after the first start. The database keeps the original password |
| Proxy exits at start | The certificate paths are wrong, or `BBA_ORIGIN` has a trailing slash |

`docker compose down` keeps the data. `docker compose down -v` permanently deletes every account and rhythm.

## Try it on your own computer first

```bash
cp .env.example .env            # fill in the three secrets
scripts/generate_dev_certs.sh   # Windows: run in Git Bash
docker compose up --build -d
```

Open <https://localhost>. Browsers refuse passkeys on a page with a certificate error, so trust `proxy/certs/bba-ca.crt` on your computer first. If ports 80 and 443 are taken, set `HTTP_PORT=8080` and `HTTPS_PORT=8443`, and use `https://localhost:8443` for both `BBA_ORIGIN` and `BBA_CORS_ORIGINS`.

For everyday development, `python scripts/start_cadence.py` is simpler and needs no certificate.

The Compose project is named `cadence`. Versions before December 2026 used `behavioral-biometric-auth`. A stack started under the old name keeps its own containers and its own database volume, and this version does not read them.

## Password changes

Nothing to set up. People add a free authenticator app the first time they change their password, so no email or SMS service is needed.

- **The server's clock must be right**, or every code is refused. Ubuntu keeps it right by default. Check with `timedatectl`, which should say `System clock synchronized: yes`.
- **`BBA_PROFILE_KEY` also encrypts the apps' keys.** If you lose it, nobody's codes work.
- **Lost phone and lost backup codes:** people can take the old app off themselves in **Settings > Your password**. It takes 3 days. Someone who also forgot their password needs you: after checking who is asking, the server's owner can remove the app from one account, which also lets a password reset work with the passkey alone:

  ```bash
  sudo docker compose exec db psql -U cadence cadence -c "DELETE FROM user_authenticators WHERE user_id = (SELECT id FROM users WHERE username = 'their-username')"
  ```

## Read problem reports (optional)

People can report a wrong lock from the lock screen or Settings. Reports are off until someone is named to read them.

1. Create your account on the site and add a passkey. Do this first, so nobody else can take the name.
2. Add your username to `.env`. It must match exactly, including capitals: `BBA_ADMIN_USERNAMES=your-username`. Separate several with commas.
3. Run `sudo docker compose up -d`. On your own computer, restart `python scripts/start_cadence.py` instead.

An **Inbox** link then appears for you, with a count of reports waiting. Answers show up in the sender's Settings.

## Turn on "Continue with Google" (optional, free)

The button appears only after you add two values from Google. Password reset needs no setup.

1. Open <https://console.cloud.google.com/auth/overview>, create a project, and fill in the app name and contact email. Choose **External** users.
2. Open **Clients > Create client** and choose **Web application**.
3. Under **Authorized redirect URIs**, add your address followed by `/login/google`, for example `https://cadence-demo.duckdns.org/login/google`. For local use, also add `http://localhost:5193/login/google`.
4. Copy the client ID and client secret into `.env` on the server. Never commit or share the secret:

   ```bash
   BBA_GOOGLE_CLIENT_ID=...
   BBA_GOOGLE_CLIENT_SECRET=...
   ```

5. Run `sudo docker compose up --build -d`, then open the sign-in page.
   On your own computer, put the same two lines in a `.env` file in the project folder and run `python scripts/start_cadence.py`. It prints whether Google sign-in is on.
6. While the project is in **Testing**, only the test users you list can sign in. Choose **Audience > Publish app** to let anyone in.

A first Google sign-in creates a new Cadence account. It does not join an existing account that uses a password.

| Google says | Fix |
|---|---|
| `redirect_uri_mismatch` | The redirect URI in step 3 must match `BBA_ORIGIN` plus `/login/google` exactly |
| Access blocked | Add yourself as a test user, or publish the app |
