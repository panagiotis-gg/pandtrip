# Travel guide

Trip planning that keeps saved places from being forgotten. See
[docs/architecture.md](docs/architecture.md) for the agreed design and roadmap.

## Requirements

- Python 3.14
- Docker Desktop, for PostgreSQL

## Setup (Windows, PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements\dev.txt
Copy-Item .env.example .env
docker compose up -d db
.venv\Scripts\python manage.py migrate
.venv\Scripts\python manage.py runserver 127.0.0.1:8020
```

Generate your own `SECRET_KEY` in `.env` as its comment shows. Then create your account and log in at
<http://127.0.0.1:8020/>. Sign-up is closed: accounts come from this command or the admin site.

```powershell
.venv\Scripts\python manage.py createsuperuser
```

PostgreSQL is published on host port 5435, and only on `127.0.0.1`, so it doesn't clash with
debt_collector on 5434. `/healthz/` reports whether the app can reach its database.

To put it online for free, see [docs/deploy-render.md](docs/deploy-render.md). To run it on your own
server, see [docs/deployment.md](docs/deployment.md).

## Everyday commands

```powershell
.venv\Scripts\pytest                        # tests (PostgreSQL must be running)
node --test "tests/js/*.test.js"            # tests for the phone-side travel-day logic
.venv\Scripts\pytest --cov                  # tests with coverage
.venv\Scripts\ruff check .                  # lint
.venv\Scripts\ruff format .                 # format
```

## Icons

The app icons, a white map pin on blue, are drawn by a script that needs no extra packages:

```powershell
python scripts\generate_icons.py
```

## Installing on an iPhone

Installing needs HTTPS, so it works once the app is deployed. Open the site in Safari and choose Share,
then Add to Home Screen.

## Translations

Greek is the default, and English the other language. Edit `locale/el/LC_MESSAGES/django.po` by hand,
then compile it. The `.mo` file is committed, and tests fail if a message has no Greek translation or
the compiled file is out of date.

```powershell
.venv\Scripts\python scripts\compile_messages.py
```

## Configuration

All configuration comes from environment variables, and `.env.example` lists them. `DEBUG` defaults
to off, so production security settings apply unless it is explicitly enabled, and the app refuses
to start without `SECRET_KEY` and `DATABASE_URL`.
