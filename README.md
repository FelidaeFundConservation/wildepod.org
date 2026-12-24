# WildePod

The Django website for WildePod, the Felidae Conservation Fund's camera-trap project. Volunteers upload
images from camera stations, detection models find the animals, people and vehicles in them, and
annotators confirm the results.

## Table of Contents

- [Local setup](#local-setup)
  - [First-time setup](#first-time-setup)
  - [Seeded logins](#seeded-logins)
  - [Trying an upload](#trying-an-upload)
  - [Changing or resetting the sample data](#changing-or-resetting-the-sample-data)
  - [What differs from the real site](#what-differs-from-the-real-site)
- [Development tasks](#development-tasks)
  - [Running the tests](#running-the-tests)
  - [Pre-commit hooks](#pre-commit-hooks)
  - [Changing styles](#changing-styles)
  - [Changing models](#changing-models)
- [Running against the cloud services](#running-against-the-cloud-services)
- [Deployment](#deployment)
- [How it works](#how-it-works)
- [License](#license)

---

## Local setup

WildePod runs entirely on your machine with `config.settings.local`: no Google Cloud login, no Dropbox
account and no access to real data. One command fills a SQLite database with sample data, so the upload,
annotation and search pages have something to show.

### First-time setup

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), which manages Python and the
   dependencies:

   ```bash
   # macOS, with Homebrew
   brew install uv

   # macOS or Linux, without Homebrew
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

   On Windows, run `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`.

2. Clone the repo and install the dependencies. This creates `.venv` with Python 3.12.

   ```bash
   git clone https://github.com/FelidaeFundConservation/wildepod.org.git
   cd wildepod.org
   uv sync
   ```

3. Create your `.env` file. The local settings won't start without one, but the example values work as
   they are.

   ```bash
   cp .env.local.example .env
   ```

4. Create the database, add the sample data and start the server:

   ```bash
   uv run manage.py migrate
   uv run manage.py seed_local_data
   uv run manage.py runserver
   ```

5. Open http://127.0.0.1:8000 and log in as `puma@wildepod.local` with the password `wildepod-local-dev`.

`manage.py` uses `config.settings.local` unless you pass `--settings` or set `DJANGO_SETTINGS_MODULE`. If
you have that variable set for another environment, unset it before running these commands.

### Seeded logins

All of them use the password `wildepod-local-dev`:

| Email | Role |
| --- | --- |
| `puma@wildepod.local` | volunteer |
| `coyote@wildepod.local` | volunteer |
| `bobcat@wildepod.local` | staff |
| `fox@wildepod.local` | expert |

To use the Django admin at `/admin/` with full permissions, create a superuser with
`uv run manage.py createsuperuser`.

### Trying an upload

Locally, uploads come from a folder instead of Dropbox:

1. Start an upload from the Upload page as usual.
2. The Finalize page names a folder under `local_uploads/`. Copy a camera card's images into it
   (subfolders are fine).
3. Tick the box and submit. The images are imported in the background: thumbnails go to `media/`, the
   capture time and GPS position are read from each photo's EXIF, and each image gets detections.

The import stops if the server restarts, which it does whenever you save a code change. To finish it, log
in as `bobcat@wildepod.local` and use **Resume Processing** on the upload list.

A photo that is already imported is skipped, and one that can't be read is kept without a thumbnail. The
server log says which.

### Changing or resetting the sample data

`seed_local_data` is meant for an empty database. On one that is already seeded, add `--flush`:

```bash
# start over
uv run manage.py seed_local_data --flush

# start over with more images
uv run manage.py seed_local_data --flush --images 100
```

`--flush` deletes **all** images, uploads, bounding boxes and locations in the local database, including
any you made yourself. It also recreates the `@wildepod.local` accounts, but never touches superusers. The
command refuses to run on anything but SQLite, so it can't reach a real database.

To reset everything, delete `db.sqlite3`, `media/` and `local_uploads/`, then run `migrate` and
`seed_local_data` again.

### What differs from the real site

| | Local | Deployed |
| --- | --- | --- |
| Database | SQLite, `db.sqlite3` | Cloud SQL (PostgreSQL) |
| Uploads | folders under `local_uploads/` | Dropbox |
| Detection | a fake detector | MegaDetector and the species model |
| Images | generated placeholders and your own uploads | camera-trap photos |
| Thumbnails | `media/` | Cloud Storage |
| Annotation queues | in memory, reset when the server restarts | Datastore |
| Email | printed in the server log | Mailgun |
| Maps | an error message, unless you add a key | Google Maps |

- **The fake detector doesn't look at the pictures.** It makes up detections from each file's content, so the
  same file always gets the same ones. The real models can't be used here, because they fetch each
  thumbnail by URL and local thumbnails aren't public.
- **Maps need a Google Maps key.** Without one, the Explore map and the map in an upload's details say
  "Oops! Something went wrong". To use them, set `GOOGLE_MAPS_API_KEY` in `.env`.
- **Uploads can use the staging Dropbox instead.** Set `UPLOAD_SOURCE=dropbox` and the
  `DROPBOX_*_STAGING` credentials in `.env`. To keep local uploads in another folder, set
  `LOCAL_UPLOADS_ROOT`.

---

## Development tasks

### Running the tests

```bash
uv sync --extra dev
DJANGO_SETTINGS_MODULE=config.settings.ci DJANGO_CI_MODE=true uv run pytest -n 4
```

These are the settings CI uses, and they need no `.env` or credentials. `-n 4` runs four tests at a time.
Add a path to run only some of them, and `--no-cov` to leave out the coverage report.

### Pre-commit hooks

The hooks format and lint the files in each commit (black, isort, flake8, djLint and others). Install them
once per clone:

```bash
uv run pre-commit install
```

### Changing styles

The compiled `siteapps/static/css/main.css` is committed, so you only need
[Sass](https://sass-lang.com/install) to change the styles. Edit the files in `siteapps/static/scss/`, not
`main.css`, and keep this running while you work:

```bash
sass --watch --style compressed ./siteapps/static/scss/main.scss:./siteapps/static/css/main.css
```

Commit the updated `main.css` with your change.

### Changing models

After changing a model, create a migration and commit it with your change:

```bash
uv run manage.py makemigrations
uv run manage.py migrate
```

---

## Running against the cloud services

Most work doesn't need this. With `config.settings.staging`, the server runs on your machine but uses the
project's cloud services, for what the local setup can't do, such as running the real models.

> **Warning:** this works on real data. Staging has its own database and Dropbox app, but its thumbnails
> are in the production bucket.

1. Ask a WildePod administrator for access to the GCP project.
2. Install the [gcloud CLI](https://cloud.google.com/sdk/docs/install) and the
   [Cloud SQL Auth Proxy](https://docs.cloud.google.com/sql/docs/postgres/sql-proxy).
3. Log in. The second command is the one the app's own credentials come from.

   ```bash
   gcloud auth login
   gcloud auth application-default login
   gcloud config set project <YOUR-PROJECT-ID>
   ```

4. Start the proxy and leave it running:

   ```bash
   cloud-sql-proxy --port 5440 <YOUR-PROJECT-ID>:us-west2:<YOUR-DB-INSTANCE>
   ```

5. In another terminal, set these variables and start the server. These settings don't read `.env`: the
   rest of the configuration comes from Secret Manager.

   ```bash
   export GOOGLE_CLOUD_PROJECT=<YOUR-PROJECT-ID>
   export USE_CLOUD_SQL_AUTH_PROXY=True
   export DJANGO_SECURE_SSL_REDIRECT=False
   export DJANGO_DEBUG=True
   export ID_TOKEN="$(gcloud auth print-identity-token -q)"
   uv run manage.py runserver --settings=config.settings.staging
   ```

   `ID_TOKEN` lets the app call the detection models, and is only read when `DJANGO_DEBUG` is on. If those
   calls start being refused, the token may have expired: export it again and restart the server.

If something goes wrong:

- **The browser switches to HTTPS and fails.** It has remembered an earlier redirect. In Chrome, delete
  `localhost` under "Delete domain security policies" at `chrome://net-internals/#hsts`, and clear its
  cached files.
- **Bucket uploads or other Google calls are refused.** Run `gcloud auth application-default login` again,
  and check the account and project with `gcloud auth list` and `gcloud config get project`.

See [CONFIGURATION.md](CONFIGURATION.md) for where each setting and secret is kept.

---

## Deployment

GitHub Actions does the deploying:

| Environment | When it deploys |
| --- | --- |
| staging | On every merge to `main` |
| prod, bhutan | When someone runs the **Deploy to Prod / Bhutan** workflow |

Both workflows compile the styles, collect the static files, deploy to App Engine and run the migrations.
The production one can also do a dry run, skip the migrations, or deploy without sending traffic to the new
version. The workflows are in [.github/workflows](.github/workflows), and
[CONFIGURATION.md](CONFIGURATION.md) describes the main variables and secrets they use. See
[DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) for the options and for deploying to prod by hand, and
[QUICK_REFERENCE.md](QUICK_REFERENCE.md) for reading logs and managing the database.

---

## How it works

1. **Upload.** A volunteer creates an upload for a camera station, adds the images and marks it complete. A
   background thread imports them: it makes thumbnails, reads each photo's capture time and position, and
   runs the detection models.
   ([upload.py](siteapps/images/processors/upload.py), [image.py](siteapps/images/processors/image.py))
2. **Queue.** Annotators are served images that still need work, from a queue prepared in advance if there
   is one, or else from a new search of the database.
   ([views/annotation.py](siteapps/images/views/annotation.py))
3. **Annotation.** Each annotator's changes to the boxes, species and activities count as votes.
   [ANNOTATION_PIPELINE.md](ANNOTATION_PIPELINE.md) follows a submission through the code.
4. **Consensus.** Votes decide whether each annotation is accepted, and staff and expert votes count for
   more. [VOTING_LOGIC.md](VOTING_LOGIC.md) has the rules.

---

## License

MIT with the Commons Clause, which does not allow selling the software. See [LICENSE](LICENSE).
