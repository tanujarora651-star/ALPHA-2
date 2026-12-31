# Operations and security

## Deployment

The bot is one process with one SQLite journal. It needs 1 GB of memory, a clock that stays in sync, and a location where Binance serves futures data. Without futures data it falls back to Binance's public spot prices, and funding, open interest and liquidations are missing.

## Cloud server

On a fresh Ubuntu 24.04 server with 1 GB of memory, as root:

`curl -fsSL https://raw.githubusercontent.com/tanujarora651-star/ALPHA-2/main/deploy/server.sh | sudo bash`

To install at first boot instead, put these two lines in the server's start-up script (DigitalOcean calls it "Initialization scripts"), then run `alpha2-password` in the server's console to see the address and a password:

```
#!/bin/bash
curl -fsSL https://raw.githubusercontent.com/tanujarora651-star/ALPHA-2/main/deploy/server.sh | bash
```

It installs a service that restarts after crashes and reboots, a firewall (only SSH, 80 and 443), HTTPS through Caddy, and a daily checked copy of the account in `/var/backups/alpha2` (14 days, on the same disk). It prints the address and the password once. `alpha2-password` makes a new password, `alpha2-update` installs the newest version, `journalctl -u alpha2` shows the log.

### With a private repository

Already installed: run `alpha2-private`, add the key it shows as a read-only deploy key on GitHub, run it again, then make the repository private.

New server while the repository is private, as root. The first block shows a key to add at `Settings > Deploy keys` without write access; run the second block after that.

```
mkdir -p -m 700 /root/.ssh; ssh-keygen -q -t ed25519 -N "" -C alpha2-server -f /root/.ssh/alpha2_deploy; cat /root/.ssh/alpha2_deploy.pub
```
```
apt-get update -qq; apt-get install -yqq git
export GIT_SSH_COMMAND="ssh -i /root/.ssh/alpha2_deploy -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
git clone -q git@github.com:tanujarora651-star/ALPHA-2.git /opt/alpha-2
git -C /opt/alpha-2 config core.sshCommand "$GIT_SSH_COMMAND"; bash /opt/alpha-2/deploy/server.sh
```

## Your own setup

Before you open it to the internet, put a reverse proxy with HTTPS in front (Caddy or Nginx) that sets `X-Forwarded-Proto`. Phones can only install the app over HTTPS. Do not expose port 8420 directly.

## Recovery

| Event | What happens |
|---|---|
| Process crash | The service manager restarts it. It waits up to 30 seconds for the old lock to lapse, plays missed bars through resting stops, reconciles, then allows entries |
| Second copy started | It stands by and never trades while the first is alive |
| Price stream drops | It reconnects with growing delays and fills missing bars over REST |
| Bad or missing bar, 5-minute shock, or a 1% gap to Coinbase | Entries stop for that market until six clean bars arrive |
| No reply to an order | The order is looked up by its ID and never resent blindly |
| Stop order fails | The position is closed at once and entries are blocked |
| No connection at start | It keeps trying and shows the reason in the app |
| Signals desk fault | Only the Signals screen stops. It says why and starts again by itself. The bot is not affected |
| Engine error | Entries are blocked until restart. Existing stops stay |

Back up with `sqlite3 data/live/alpha2.db ".backup backup.db"`, and the same for the two `exchange_*.db` files. The server install does this every day (see below).

## Security

- No exchange keys are used, stored or accepted.
- Passwords are stored as salted scrypt hashes. Sessions are random tokens, stored hashed, in HttpOnly SameSite=Strict cookies. Eight failed sign-ins in five minutes locks sign-in.
- Changes need a custom header, which blocks cross-site requests. A content security policy limits what the page can load.
- Risk ceilings are constants in code. The API can tighten limits but not raise them past the ceilings.
- The audit log is hash-chained, so edits are detectable. Someone with full disk access could still rebuild the whole chain.
- No language model is connected, so there is no prompt-injection path to orders.
- LightGBM 4.7.0 has an open advisory (CVE-2026-92786) without a fixed release. It is used only in offline research on data we build ourselves. The trading process does not import it.
- The content security policy allows inline scripts, because the static Next.js build needs them.
