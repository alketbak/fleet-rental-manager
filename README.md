# Fleet Rental Manager

> **Demo project.** A reservation calendar built for one small car rental company in Albania and published
> here as a demo. All names, phone numbers and plates in the code and the sample data are made up.
> It is not a hosted service and comes with no support or warranty.

![The timeline: every car and its bookings for the week, coloured by status](docs/screenshots/timeline.png)

A reservation calendar for a small rental fleet (built for about 25 cars and a few hundred bookings a year).
Staff enter bookings by hand; there is no public booking form and no online payment.

- **Timeline** of all cars: click a booking to open it, drag it to another car or other dates, show a day, a week,
  two weeks or a month, full screen. Works on a phone too.
- **No double bookings:** a car can't be booked twice for the same time, enforced by the database itself.
- **Daily plan** for the phone: today's pickups and returns, with call buttons and one-tap *Rented* / *Returned*.
- **Reservations list, search** (name, phone or plate; accents ignored) and an **availability check**.
- **Reports:** bookings, rental days, utilisation and revenue by month and by car, downloadable as Excel or CSV.
- **English or Albanian:** the EN / SQ switch is in the top bar (in the Menu on a phone) and on the login page.
- **Production setup:** HTTPS with Caddy, nightly database backups, step-by-step server guide below.

Django 5.2 + PostgreSQL 17, server-rendered with htmx and vis-timeline, run with Docker Compose.

<img src="docs/screenshots/daily-plan-phone.png" alt="The daily plan on a phone: overdue returns and today's pickups" width="300">

*The daily plan on a phone*

![The timeline in Albanian](docs/screenshots/timeline-albanian.png)

*The same timeline in Albanian*

- [Try it locally](#try-it-locally)
- [Deploying to a fresh Ubuntu VPS](#deploying-to-a-fresh-ubuntu-vps)
- [Creating the first admin user](#creating-the-first-admin-user)
- [Updating](#updating-to-a-new-version)
- [Backups and restoring](#backups)
- [Where things are](#where-things-are)

---

## Try it locally

Only [Docker Desktop](https://www.docker.com/products/docker-desktop/) is needed: Python and Postgres run in containers.

```bash
git clone https://github.com/alketbak/fleet-rental-manager.git
cd fleet-rental-manager
docker compose up --build -d                                # Postgres + Django on http://localhost:8000
docker compose exec web python manage.py seed_demo          # sample cars and bookings around today (empty DB only)
docker compose exec web python manage.py createsuperuser    # your login
```

Open http://localhost:8000 and log in. The orange **Demo** label next to the app name shows that this is the
development setup; set `DEMO_MODE=0` in a `.env` file to hide it (production has it off).

Migrations run automatically when the `web` container starts. Code changes reload automatically, except new
files under `templatetags/` and new migrations: run `docker compose restart web` for those.

```bash
docker compose run --rm web python manage.py test           # run the tests (throw-away test database)
docker compose run --rm web python manage.py makemigrations # after changing models
docker compose down                                         # stop (data stays in the pgdata volume)
docker compose down -v                                      # stop and DELETE the local database
```

No `.env` is needed for development. To try it on your phone, create a `.env` containing
`DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,<your computer's LAN IP>`, run `docker compose up -d`, and open
`http://<your computer's LAN IP>:8000/day/` on a phone on the same Wi-Fi.

Times are shown in Tirana time; change `TIME_ZONE` in `config/settings.py` for another place.

---

## Deploying to a fresh Ubuntu VPS

What you need:

- An Ubuntu 22.04 or 24.04 server (1 GB RAM is enough) with SSH access.
- A domain or subdomain, e.g. `calendar.yourcompany.al`, with a DNS **A record pointing at the server's IP**.
  Caddy needs this to get the HTTPS certificate, so set it up first and wait until `ping calendar.yourcompany.al`
  shows the server's IP.

### 1. Install Docker

On the server (as a user with `sudo`), following Docker's official instructions for Ubuntu:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER    # then log out and back in, so `docker` works without sudo
```

### 2. Open the firewall

Only SSH and the web ports. The database is never exposed: it is only reachable from the other containers.

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw enable
```

### 3. Copy the code to the server

Either clone it from GitHub (recommended):

```bash
git clone https://github.com/alketbak/fleet-rental-manager.git ~/rental-calendar
```

or copy it from your computer, from inside the project folder:

```bash
rsync -av --exclude .env --exclude backups --exclude staticfiles --exclude __pycache__ \
  ./ <user>@<server>:~/rental-calendar/
```

### 4. Configure

```bash
cd ~/rental-calendar
cp .env.example .env
chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(50))"   # run twice: secret key and DB password
nano .env
```

Set at least `DOMAIN`, `DJANGO_SECRET_KEY` and `POSTGRES_PASSWORD`. Keep a copy of `.env` somewhere safe,
like a password manager: you need the same `POSTGRES_PASSWORD` to restore a backup on a new server.

### 5. Start

```bash
docker compose -f compose.prod.yml up -d --build
docker compose -f compose.prod.yml ps        # db, web, caddy and backup should be "Up"
```

Open `https://<your domain>`. The first request can take a few seconds while Caddy gets the certificate.
If it doesn't work, check `docker compose -f compose.prod.yml logs caddy`: the usual cause is DNS that doesn't
point at the server yet, or ports 80/443 blocked by the hosting provider's firewall.

All containers restart automatically after a crash or a server reboot.

---

## Creating the first admin user

```bash
docker compose -f compose.prod.yml exec web python manage.py createsuperuser
```

Enter a username, press Enter to skip the email, then type the password twice. Nothing appears while you type
the password; that's normal. Then log in at `https://<your domain>/admin/` and:

1. **Cars:** add each car with its plate and display order (lower numbers appear higher on the timeline and
   first in the car lists). To bring in the whole fleet from a RentSyst vehicle export instead, run this
   from the folder on your computer that holds the CSV (it only takes Brand + Mark as the name and the
   Registration Number as the plate; running it again updates the cars instead of duplicating them):

   ```bash
   ssh <user>@<server> "cd ~/rental-calendar && docker compose -f compose.prod.yml exec -T web python manage.py import_cars -" < vehicles.csv
   ```

   Then check the cars in admin and set the display order if you want a different order. Untick *Active* for a car you sell or take off the road: it disappears from the
   calendar and the availability check, but its booking history is kept.
2. **Users:** add one user per staff member (*Add user*, then set a password).
   - Staff only need to log in: leave *Staff status* off and they can use everything except `/admin/`.
   - Tick *Staff status* + *Superuser status* only for people who manage cars and users.

Don't run `seed_demo` on the server: it's sample data for trying the app.

---

## Updating to a new version

```bash
cd ~/rental-calendar
git pull                                         # or rsync the new code again, as in step 3
docker compose -f compose.prod.yml up -d --build
```

Database migrations run automatically when the new `web` container starts.

---

## Backups

The `backup` container runs `pg_dump` every night at 03:00 (Tirana time) and keeps the last **14 days** of
dumps in `~/rental-calendar/backups/`, named like `rental-2026-12-04_0300.dump`. Change the time and number of days
with `BACKUP_TIME` and `BACKUP_KEEP_DAYS` in `.env`.

```bash
ls -lh ~/rental-calendar/backups/                                            # list backups
docker compose -f compose.prod.yml logs backup                               # "saved ..." lines, or FAILED
docker compose -f compose.prod.yml exec backup sh /usr/local/bin/backup.sh now   # take a backup right now
```

**Copy the backups off the server.** Dumps on the same server don't help if the server itself is lost.
For example, from your own computer (or a cron job on another machine):

```bash
rsync -av <user>@<server>:~/rental-calendar/backups/ ~/RentalCalendarBackups/
```

or use your hosting provider's snapshot feature in addition.

### Restoring a backup

This **replaces the whole database** with the dump: everything entered after that backup is lost.
Take a fresh backup first (see above) if the current data might still be useful.

```bash
cd ~/rental-calendar
DUMP=backups/rental-2026-12-04_0300.dump                         # the backup to restore

docker compose -f compose.prod.yml stop web backup               # nobody can make changes meanwhile
docker compose -f compose.prod.yml exec -T db dropdb -U rental --force rental
docker compose -f compose.prod.yml exec -T db createdb -U rental rental
docker compose -f compose.prod.yml exec -T db pg_restore -U rental -d rental --no-owner < "$DUMP"
docker compose -f compose.prod.yml start web backup
```

(If you changed `POSTGRES_USER` or `POSTGRES_DB` in `.env`, use those instead of `rental`.)

The dump contains everything: cars, bookings, status history and user accounts, so everyone logs in with
the passwords they had at that time. This procedure was tested end to end: the restored database had all
bookings and history back, logins worked, and the no-overlap rule was still enforced.

**On a new server:** follow the deployment steps with the **same `POSTGRES_PASSWORD`**, start once so the
database exists, copy the dump into `backups/`, then run the commands above.

---

## Where things are

- `rentals/models.py`: Car, Reservation, StatusChange, plus the overlap rule
  (model validation + Postgres exclusion constraint).
- `rentals/services.py`: status changes (booked → rented → returned, booked → cancelled), undo, drag moves,
  the daily plan, search and availability queries.
- `rentals/admin.py`: Django admin for cars and reservations, including status actions.
- `rentals/views/`: the timeline page and its JSON endpoint (`/api/timeline/`), the reservation modal and the
  drag endpoint (`/reservations/<id>/move/`), the daily plan (`/day/`), the list of all reservations
  (`/reservations/`), search (`/search/`) and availability (`/availability/`).
- `rentals/reports.py`: the Reports page statistics (by month, by car, bookings list) and the Excel / CSV
  downloads (`/reports/`). How each number is counted is explained at the bottom of that page.
- `rentals/static/rentals/timeline.js`: the vis-timeline calendar (zoom presets, click to open, drag to move).
- `rentals/static/rentals/modal.js`: the booking modal and notices, shared by all pages.
- `rentals/static/rentals/vendor/`: htmx 2.0.11 and vis-timeline 8.5.6, copied in unchanged from npm with their licenses.
- `compose.yml` (development), `compose.prod.yml` + `Caddyfile` (production), `scripts/backup.sh` (backups).
- `locale/sq/LC_MESSAGES/`: the Albanian translations. `django.po` holds the page and message texts,
  `djangojs.po` the few texts of the scripts. Without a choice made with the EN / SQ switch, a browser set
  to Albanian gets Albanian, every other one English.

### Changing or adding texts

Write texts in English, marked for translation (`{% translate %}` in templates, `gettext` / `_()` in Python and
the scripts), then update the Albanian:

```bash
docker compose exec web python manage.py makemessages -l sq --no-obsolete --no-location --ignore "staticfiles/*" --ignore "backups/*"
docker compose exec web python manage.py makemessages -d djangojs -l sq --no-obsolete --no-location --ignore "staticfiles/*" --ignore "backups/*" --ignore "rentals/static/rentals/vendor/*"
```

Fill in the new empty `msgstr ""` lines in the two `.po` files (and remove any `#, fuzzy` line above an entry
after checking its translation), then compile and restart:

```bash
docker compose exec web python manage.py compilemessages --locale sq
```

A test (`rentals/tests/test_language.py`) fails while any text is left untranslated. The production image
compiles the translations itself when it is built.

Name search ignores accents (Postgres `unaccent`, migration 0002). Times are stored in UTC and always shown in
Tirana time (`Europe/Tirane`), on the server and in the browser.
