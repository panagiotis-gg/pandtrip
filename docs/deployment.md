# Deployment on your own server

For free hosting with no server to look after, see [deploy-render.md](deploy-render.md).

This runs the app, PostgreSQL and Caddy on one server with Docker. Caddy gets the HTTPS certificate
by itself, and iPhones and Android phones need that HTTPS to install the app.

## What you need

- A small Linux server in the EU, with 1 GB of memory or more, and Docker installed.
- A domain or subdomain used only for this app, such as `trips.your-domain.example`. The app tells
  browsers to use HTTPS for that name and its subdomains for a year, so don't share a name that also
  serves plain-HTTP sites.
- An account with an email provider that gives you SMTP details, for password resets, invitations and
  address confirmation.

## First deployment

1. Point the domain's DNS `A` record at the server's IP address.
2. Allow only ports 22, 80 and 443 through the firewall.
3. Copy the project to the server, and create the settings file:

   ```bash
   git clone <your repository> travel_guide
   cd travel_guide
   cp .env.production.example .env.production
   chmod 600 .env.production
   ```

4. Fill in every value in `.env.production`. Generate `SECRET_KEY` and `POSTGRES_PASSWORD` with
   `openssl rand -hex 32`.
5. Start everything, which also creates the database tables:

   ```bash
   docker compose -f compose.prod.yml --env-file .env.production up -d --build
   ```

6. Create your own administrator account:

   ```bash
   docker compose -f compose.prod.yml --env-file .env.production exec web python manage.py createsuperuser
   ```

7. Open `https://your-domain/healthz/`, which should show `{"status": "ok"}`, then log in.


## Installing on a phone

- **iPhone:** open the site in Safari, then choose Share and Add to Home Screen.
- **Android:** open the site in Chrome, then choose Install app from the menu.


## Check that email works

Request a password reset for your own account, and confirm that the email arrives and its link opens
the site. If it doesn't, look for "Could not send an email" in the logs.

```bash
docker compose -f compose.prod.yml --env-file .env.production logs web
```

## Backups

`scripts/backup.sh` writes a dump to `backups/` and keeps the newest 14. Run it nightly from cron:

```cron
0 3 * * * /home/you/travel_guide/scripts/backup.sh >> /home/you/backup.log 2>&1
```

**A backup on the same server doesn't survive losing that server.** Copy `backups/` somewhere else,
such as storage from another provider. The dumps hold everyone's trips and saved places, so encrypt them
before they leave the server:

```bash
gpg --symmetric --cipher-algo AES256 backups/<file>.dump
```

To restore, which replaces all current data:

```bash
scripts/restore.sh backups/<file>.dump
```

Try a restore on a spare server before you rely on it. If you ever lose `.env.production`, generate a
new `SECRET_KEY`, which only logs everyone out. The database password is whatever the data volume
was created with.

## Updating

Take a backup, then:

```bash
scripts/backup.sh
git pull
docker compose -f compose.prod.yml --env-file .env.production up -d --build
```

Migrations run when the app starts. If an update goes wrong, return to the previous commit and restore
the backup you just took, because old code may not understand a migrated database.

## Before going live

- [ ] `https://your-domain/healthz/` shows `{"status": "ok"}`
- [ ] `http://your-domain/` redirects to HTTPS
- [ ] A password reset email arrives and works
- [ ] The app installs on an iPhone and an Android phone
- [ ] The nightly backup runs, and copies leave the server
- [ ] You've restored a backup at least once
- [ ] Only ports 22, 80 and 443 are open

## Known limits

- Login lockouts and email limits are per worker process, so a determined attacker gets about twice the
  stated attempts. A shared cache would close this if the app ever grows past a few people.
- There's no two-factor login. It's worth adding before opening the app to people you don't know.
- The app sends no alerts. Point an uptime monitor at `/healthz/` to hear about outages.
