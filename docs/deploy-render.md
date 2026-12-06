# Free deployment on Render and Neon

This runs the app on Render's free plan and keeps the database on Neon's free plan. You need no server
to look after. Your laptop can stay off, and updates deploy when you push to `main`.

**What free costs you:**

- After 15 idle minutes the app goes to sleep, and the next visit takes about a minute to load. Don't
  try to keep it awake with pings, which Render's staff have called abuse of the platform.
- The app can't send email, because Render's free plan blocks SMTP. Share invitation links by hand, and
  reset forgotten passwords as shown below.
- Render allows 750 free hours a month and Neon 100 compute hours. Either running out pauses the app
  until next month. A sleeping app uses neither, so a few travellers shouldn't reach them.
- Once trips are kept on the phone (M6), a sleeping server only delays syncing, not opening your trip.

Both plans can change, so check them now and then.

## 1. Create the database on Neon

1. Sign up at <https://neon.com>.
2. Create a project using **Postgres 18** and an EU region, such as Frankfurt.
3. On the project dashboard, click **Connect**, and turn **Connection pooling off**.
4. Copy the connection string, which starts with `postgresql://`. This is your `DATABASE_URL`. It
   contains the database password, so treat it like one.

## 2. Create the app on Render

1. Sign up at <https://render.com> and connect your GitHub account, giving it access to the
   `travel-guide` repository.
2. Choose **New**, then **Blueprint**, and select the repository. Render reads `render.yaml`.
3. When asked for `DATABASE_URL`, paste the string from Neon. For `NOMINATIM_USER_AGENT`, give the
   app's name and a way to reach you, such as `travel-guide-app/0.1 (you@example.com)`, because
   OpenStreetMap's place search asks for one. `ORS_API_KEY` is optional: a free key from
   openrouteservice.org gives real walking, cycling and driving times instead of estimates.
4. Click **Apply** and wait for the deploy to finish. The first one takes several minutes.
5. Open `https://<your-app>.onrender.com/healthz/`, which should show `{"status": "ok"}`.

If the name `travel-guide` is taken, Render gives you a similar address.

## 3. Create your account

Public sign-up is closed, so bots can't create accounts. Create your admin account from your laptop.
In PowerShell, in the project folder:

```powershell
$env:DATABASE_URL = "<the Neon connection string>"
.venv\Scripts\python manage.py createsuperuser
Remove-Item Env:DATABASE_URL
```

Then log in at your Render address. Inviting
companions to a trip in release 2.

## 4. Turn on backups

**Do this before adding real data.** The free plans keep your only copy, so these nightly backups are
what protects it.

1. In the GitHub repository, open **Settings**, then **Secrets and variables**, then **Actions**, and
   add two secrets:
   - `BACKUP_DATABASE_URL`: the Neon connection string
   - `BACKUP_PASSPHRASE`: a long passphrase of your own
2. **Save the passphrase in your password manager.** Without it, the backups can't be opened.
3. In the **Actions** tab, open **Database backup**, click **Run workflow**, and confirm that it finishes
   with a green tick and a `database-backup` file.

Backups run nightly and stay for 30 days. To be safe against losing your GitHub account too, download
one to your own computer now and then.

### Restoring a backup

This replaces all current data. Download the backup from the Actions tab and unzip it, then:

```bash
gpg --output backup.dump --decrypt backup.dump.gpg
```

```bash
docker run --rm -i -e DATABASE_URL="<the Neon connection string>" postgres:18-alpine sh -c 'pg_restore -d "$DATABASE_URL" --clean --if-exists --no-owner --single-transaction' < backup.dump
```

Try this once on a spare Neon project before you rely on it.

## 5. Install it on your phones


## 5. Install it on your iPhone

Open the site in Safari, then choose Share and Add to Home Screen. Installing needs HTTPS, which
Render provides, so a phone can't install it from a development server on your laptop.

## Everyday tasks

**Updating the app:** push to `main`. Render deploys it and runs any migrations.

**Resetting a forgotten password:** run this from your laptop, as in step 3:

```powershell
$env:DATABASE_URL = "<the Neon connection string>"
.venv\Scripts\python manage.py changepassword <email>
Remove-Item Env:DATABASE_URL
```

**Morning summaries (optional):** run `.venv\Scripts\python manage.py vapid_keys` once and keep
the two keys. Set `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT` (`mailto:` plus a way
to reach you) in Render, and the same three as GitHub repository secrets, next to
`BACKUP_DATABASE_URL`. The **Morning summaries** workflow then sends them each morning. Changing the
keys later means everyone has to switch the summary on again.

**Moving away later:** the database is independent of Render. Restore a backup anywhere, and follow
[deployment.md](deployment.md) to run the app on your own server.

## Before relying on it

- [ ] `/healthz/` shows `{"status": "ok"}`
- [ ] You can log in and create a trip
- [ ] The app installs on your iPhone, with the blue pin icon
- [ ] The backup workflow has run and produced a file
- [ ] You've saved the passphrase and tried a restore
