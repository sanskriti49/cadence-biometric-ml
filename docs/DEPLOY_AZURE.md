# Deploying Cadence on Azure for Students

This sets up one small server with a free web address and HTTPS. Allow about an hour the first time.

**Cost:** about $24 a month running all the time, or about $9 at 4 hours a day (Central India list prices, December 2026, before tax). $100 lasts about 4 or 10 months.

These steps were checked against Microsoft's documentation but have not been run on a real Azure account.

Blocks marked **PC** run in PowerShell on your computer. Blocks marked **Server** run on the Azure server, after you connect to it.

## Before you start

**Push the latest code to GitHub.** The server downloads Cadence from there, so anything that exists only on your computer will be missing.

## 1. Install the Azure tool

**PC:**

```powershell
winget install --exact --id Microsoft.AzureCLI
```

Close PowerShell, open it again, and sign in with your student account:

```powershell
az login
```

```powershell
az account show --query name
```

The last command should show your student subscription.

## 2. Check which regions you may use

Student accounts can only create servers in a few regions. **PC:**

```powershell
az policy assignment list --disable-scope-strict-match --query "[].parameters.listOfAllowedLocations.value"
```

Use only a region from that list. A size that looks available anywhere else will still be refused. Then check the size:

```powershell
az vm list-skus --location centralindia --size Standard_B2als_v2 --all --output table
```

| Restrictions | Meaning |
|---|---|
| `None` | Available |
| `type: Zone` only | You can't choose a specific zone. These steps don't choose one, so the size may still work. The test in step 3 tells you |
| `type: Location` | Blocked in this region. Use another size or region |

If you change region or size, use the new one in every command below, and check its price first.

## 3. Create the server

**PC**, one at a time. New subscriptions must first switch on Azure's server features. This is free and can take a few minutes:

```powershell
az provider register --namespace Microsoft.Compute --wait
```

```powershell
az provider register --namespace Microsoft.Network --wait
```

```powershell
az provider register --namespace Microsoft.DevTestLab --wait
```

Create an empty, free container for everything:

```powershell
az group create --name cadence-rg --location centralindia
```

Test the server settings. `--validate` creates nothing and costs nothing:

```powershell
az vm create --resource-group cadence-rg --name cadence-vm --location centralindia --image Canonical:ubuntu-24_04-lts:server:latest --size Standard_B2als_v2 --storage-sku StandardSSD_LRS --public-ip-sku Standard --admin-username azureuser --generate-ssh-keys --validate
```

If that shows no error, create the server:

```powershell
az vm create --resource-group cadence-rg --name cadence-vm --location centralindia --image Canonical:ubuntu-24_04-lts:server:latest --size Standard_B2als_v2 --storage-sku StandardSSD_LRS --public-ip-sku Standard --admin-username azureuser --generate-ssh-keys
```

Charges start here. Write down the `publicIpAddress` it prints.

Your sign-in key is saved in the `.ssh` folder of your Windows user folder. Keep it private. There is no password, so losing the key locks you out.

Open the web ports:

```powershell
az vm open-port --resource-group cadence-rg --name cadence-vm --port 80,443 --priority 900
```

## 4. Protect your credit

**Switch off automatically every night.** The time is in UTC, so `1730` is 11:00 PM in India. **PC:**

```powershell
az vm auto-shutdown --resource-group cadence-rg --name cadence-vm --time 1730
```

**Set alerts.** In the [Azure portal](https://portal.azure.com), search for **Cost Management**, open **Budgets**, and add a $25 monthly budget with an email alert at 80%. An alert only warns you. It does not stop the server.

## 5. Get a free web address

1. Sign in at [duckdns.org](https://www.duckdns.org).
2. Add a name, for example `cadence-demo`. This gives you `cadence-demo.duckdns.org`.
3. Put the server's IP address in **current ip** and press **update ip**.

**Choose the name carefully.** Every passkey is tied to it, so changing it later breaks them all. If you move to another server, keep the name and update only the IP address.

Azure also offers a free `cloudapp.azure.com` name. Avoid it here: it shares certificate limits with other Azure customers, and you lose it if you leave Azure.

Check it. **PC:**

```powershell
nslookup cadence-demo.duckdns.org
```

It should show your server's IP address before you continue.

## 6. Connect and install Docker

**PC**, using your own IP address:

```powershell
ssh azureuser@203.0.113.10
```

Type `yes` the first time. Then, **Server:**

```bash
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2 docker-buildx git certbot
```

## 7. Install Cadence

**Server.** Put your own name on the first line:

```bash
DOMAIN=cadence-demo.duckdns.org
git clone https://github.com/sanskriti49/cadence-biometric-ml.git cadence
cd cadence
sudo certbot certonly --standalone -d "$DOMAIN"
```

Certbot asks for an email address and whether you accept its terms. Then create the settings, in the same window:

```bash
(umask 077; cat > .env <<EOF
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
)
```

Run that block **once only**. Running it again replaces the secrets, and saved rhythms can no longer be opened.

Start Cadence. The first build takes several minutes:

```bash
sudo docker compose up --build -d
sudo docker compose ps -a
```

`migrate` should show `Exited (0)`. `db`, `backend`, `frontend` and `proxy` should show `healthy`, and `prune` should show `Up`.

Open `https://cadence-demo.duckdns.org` and follow [Check it](DEPLOYMENT.md#5-check-it). Then set up certificate renewal from [Keep it running](DEPLOYMENT.md#keep-it-running).

## Everyday use

**Stop it** when you are not using it. **PC:**

```powershell
az vm deallocate --resource-group cadence-rg --name cadence-vm
```

Use this command or **Stop** in the portal. Shutting down from inside the server keeps charging you. While stopped, the disk and address still cost about $6 a month.

**Start it** about 5 minutes before a demo:

```powershell
az vm start --resource-group cadence-rg --name cadence-vm
```

Cadence starts by itself, and the address stays the same. If the page has not loaded after a few minutes, connect and run `cd cadence && sudo docker compose up -d`.

**Check whether you are being charged:**

```powershell
az vm show --resource-group cadence-rg --name cadence-vm --show-details --query powerState
```

`VM deallocated` means the server itself is not charging you.

**Back up** before every update, and before your credit runs out. **Server:**

```bash
cd ~/cadence
sudo docker compose exec -T db pg_dump -U cadence cadence | gzip > backup.sql.gz
```

Type `exit` to leave the server, then copy the backup and the settings to your computer. Your key exists only on your computer, so these fail with `Permission denied` if you run them on the server. **PC:**

```powershell
scp azureuser@203.0.113.10:cadence/backup.sql.gz "$HOME/cadence-backup.sql.gz"
```

```powershell
scp azureuser@203.0.113.10:cadence/.env "$HOME/cadence-server.env"
```

Keep both private, in separate places, and out of Git. A backup is no use for saved rhythms without the `BBA_PROFILE_KEY` in the settings file.

## If something goes wrong

| Problem | What to do |
|---|---|
| `RequestDisallowedByAzure` or a policy error | Your student account can't use that region. Use one from the list in step 2 |
| `SkuNotAvailable` or a quota error | Try another allowed region or size, and check its price first |
| Certbot fails | Check that the DuckDNS name shows the right IP, port 80 is open, and Cadence is not running yet |
| `ssh` times out | The server is probably stopped. Start it |
| The page doesn't open | On the server, run `sudo docker compose ps -a`, then `sudo docker compose logs --tail 100 proxy backend` |

More causes are listed under [Common mistakes](DEPLOYMENT.md#common-mistakes).

## Delete everything

This **permanently deletes** the server, its disk, every account and every rhythm, and stops all charges. Back up first if you want to keep anything:

```powershell
az group delete --name cadence-rg
```
