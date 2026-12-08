# Free deployment on Render and Neon

This runs the app on Render's free plan and keeps the database on Neon's free plan. You need no server
to look after. Your laptop can stay off, and updates deploy when you push to `main`.

**What free costs you:**

- After 15 idle minutes the app goes to sleep, and the next visit takes about a minute to load. Don't
  try to keep it awake with pings, which Render's staff have called abuse of the platform. The Today
  screen opens from the phone's own copy, so a sleeping server only delays syncing.
- The app can't send email, because Render's free plan blocks SMTP. Reset forgotten passwords as
  shown below.
- Render allows 750 free hours a month and Neon 100 compute hours. Either running out pauses the app
  until next month. A sleeping app uses neither, so a few travellers shouldn't reach them.

Both plans can change, so check them now and then.

## 1. Create the database on Neon

1. Sign up at <https://neon.com>.
2. Create a project using **Postgres 18** and an EU region, such as Frankfurt.
3. On the project dashboard, click **Connect**, and turn **Connection pooling off**.
4. Copy the connection string, which starts with `postgresql://`. This is your `DATABASE_URL`. It
   contains the database password, so treat it like one.

## 2. Create the app on Render

1. Sign up at <https://render.com> and connect your GitHub account, giving it access to the
   `pandtrip` repository.
2. Choose **New**, then **Blueprint**, and select the repository. Render reads `render.yaml`.
3. Fill in what it asks for:
   - `DATABASE_URL`: the string from Neon.
   - `NOMINATIM_USER_AGENT`: the app's name and a way to reach you, such as
     `travel-guide-app/0.1 (you@example.com)`. OpenStreetMap and Wikimedia ask for one, and the app
     uses it for place search, photos and descriptions.
   - `ORS_API_KEY` (optional): a free key from openrouteservice.org gives real walking, cycling and
     driving times instead of estimates. Leave it empty to start.
   - `GOOGLE_PLACES_API_KEY` (optional): shows Google ratings on your places, see below. Leave it
     empty to start.
   - `PLAN_AI_API_KEY` (optional): a free Gemini key from aistudio.google.com lets an AI pick and
     explain suggested day plans. Without it, suggestions are put together by simpler rules.
   - `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` (optional): for morning summaries, see
     below. Leave them empty to start.
4. Click **Apply** and wait for the deploy to finish. The first one takes several minutes.
5. Open `https://<your-app>.onrender.com/healthz/`, which should show `{"status": "ok"}`.

If the name `travel-guide` is taken, Render gives you a similar address.

## 3. Create your account

Public sign-up is closed, so bots can't create accounts. Create yours from your laptop. In PowerShell,
in the project folder:

```powershell
$env:DATABASE_URL = "<the Neon connection string>"
.venv\Scripts\python manage.py createsuperuser
Remove-Item Env:DATABASE_URL
```

Then log in at your Render address. Inviting companions to a trip comes in release 2; until then, more
accounts are added at `/admin/`.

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

## 5. Install it on your iPhone

Open the site in Safari, then choose Share and Add to Home Screen. Installing needs HTTPS, which
Render provides, so a phone can't install it from a development server on your laptop. Open it once
from the Home Screen while online, so the Today screen and your trips are saved on the phone.

## 6. Bring in your Google Maps places

What you imported on your laptop stays in your laptop's database; the live app starts empty. In the
app, go to **Μέρη → Εισαγωγή από Google Maps** and upload the same Takeout zip again. Then fill in
photos and descriptions for all of them at once, from your laptop:

```powershell
$env:DATABASE_URL = "<the Neon connection string>"
.venv\Scripts\python manage.py fill_place_details
Remove-Item Env:DATABASE_URL
```

(Places get them anyway the first time their page is opened.)

## Optional: morning summaries

1. Run `.venv\Scripts\python manage.py vapid_keys` once and keep the two keys in your password manager.
2. In Render, set `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, and `VAPID_SUBJECT` (`mailto:` plus a way
   to reach you).
3. Add the same three as GitHub repository secrets, next to `BACKUP_DATABASE_URL`. The **Morning
   summaries** workflow then sends them each morning at 05:00 UTC.
4. On the iPhone, open the app from the Home Screen, open a trip, and turn on **Πρωινή σύνοψη**.

Changing the keys later means everyone has to switch the summary on again.

## Optional: Google ratings

Google gives 1,000 rating lookups a month free; after that it charges about $20 per 1,000. The app
stops itself at 30 a day (`GOOGLE_RATINGS_PER_DAY`), which stays inside the free amount. To be safe
even if that number is raised by mistake, also cap it at Google:

1. At <https://console.cloud.google.com>, create a project and add a billing account (Google asks
   for one even for the free amount).
2. Under **APIs & Services**, enable **Places API (New)**.
3. Under **Credentials**, create an API key. Edit it: under **API restrictions** choose **Restrict
   key** and tick only **Places API (New)**.
4. Under **APIs & Services → Places API (New) → Quotas**, set the requests per day to 30.
5. Optionally, under **Billing → Budgets & alerts**, add a budget of 1 with an email alert.
6. In Render, under the service's **Environment**, set `GOOGLE_PLACES_API_KEY` to the key and save.
   Render redeploys by itself.

Ratings then appear on each place's page, and the places list has a **Google ratings** button.

## Everyday tasks

**Updating the app:** push to `main`. Render deploys it and runs any migrations.

**Resetting a forgotten password:** run this from your laptop, as in step 3:

```powershell
$env:DATABASE_URL = "<the Neon connection string>"
.venv\Scripts\python manage.py changepassword <email>
Remove-Item Env:DATABASE_URL
```

**Moving away later:** the database is independent of Render. Restore a backup anywhere, and follow
[deployment.md](deployment.md) to run the app on your own server.

## Before relying on it

- [ ] `/healthz/` shows `{"status": "ok"}`
- [ ] You can log in and create a trip
- [ ] The app installs on your iPhone, with the blue pin icon
- [ ] With the iPhone in airplane mode, Today still opens and shows your plan
- [ ] Listening to a place's description uses a Greek voice
- [ ] The backup workflow has run and produced a file
- [ ] You've saved the passphrase and tried a restore
