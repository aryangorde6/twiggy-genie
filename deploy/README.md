# Deployment

One small server (AWS t4g.small, Mumbai) runs three containers: Caddy for HTTPS, the app, and Postgres. It costs about $14 a month and never sleeps, so the first visitor doesn't wait for a start.

| File | What it does |
|---|---|
| `server.yaml` | The server, its fixed address, its firewall and its role, as one CloudFormation stack |
| `compose.yaml`, `Caddyfile` | The three containers and how they reach each other |
| `genie.env` | Which model to use and in which regions. No secrets |
| `release.sh` | Puts the last commit on the server |
| `clean-up.sql` | Forgets, once a day, the test shoppers, guests, bills and apps that nobody can use any more |
| `app-role.sh` | Gives the app a database role of its own, which is not a superuser. `release.sh` runs it on the server |

**No secret is stored in this repository or typed by hand.** The server signs in to the model with its own role, which may call that one model and be managed through AWS Systems Manager for releases. The database passwords and the secret behind the log-in codes are made on the server, in `/srv/genie/.env`, and stay there. Keep that secret when you move the server: without it nobody's authenticator app works any more.

**No port is open for signing in.** Only 80 and 443 are. Releases run through AWS Systems Manager.

## First time

```bash
aws cloudformation deploy --stack-name twiggy-genie --template-file deploy/server.yaml \
  --capabilities CAPABILITY_IAM --parameter-overrides Vpc=vpc-... Subnet=subnet-...
aws cloudformation describe-stacks --stack-name twiggy-genie --query 'Stacks[0].Outputs'
```

Don't run the first command again on a running stack. A newer Ubuntu image would replace the server, and its database with it.

Point a DNS A record at `PublicIp` before the first release, and Caddy gets the certificate by itself. If the name came later, Caddy tries again within ten minutes or so. Restarting the `web` container makes it try at once.

## Each release

```bash
SITE=genie.example.com deploy/release.sh
python3 tests/smoke.py https://genie.example.com --model
```

To go back, check out an older commit and release it. The database is kept between releases.

## Removing it

`aws cloudformation delete-stack --stack-name twiggy-genie` deletes the server with its database, the address and the role.
