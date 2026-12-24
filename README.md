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
  - [Setting up a new GCP project](#setting-up-a-new-gcp-project)
  - [Deploying a new species detection model](#deploying-a-new-species-detection-model)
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

5. Open http://127.0.0.1:8000 and log in as `ana@wildepod.local` with the password `wildepod-local-dev`.

`manage.py` uses `config.settings.local` unless you pass `--settings` or set `DJANGO_SETTINGS_MODULE`. If
you have that variable set for another environment, unset it before running these commands.

### Seeded logins

All of them use the password `wildepod-local-dev`:

| Email | Role |
| --- | --- |
| `ana@wildepod.local` | volunteer |
| `ben@wildepod.local` | volunteer |
| `bobcat@wildepod.local` | staff |
| `dana@wildepod.local` | expert |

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
| Thumbnails | `media/` | Cloud Storage |
| Annotation queues | in memory, reset when the server restarts | Datastore |
| Email | printed in the server log | Mailgun |
| Maps | an error message, unless you add a key | Google Maps |

- **The fake detector doesn't look at the pictures.** It picks a result from each file's content, so the
  same file always gets the same one, and a folder gets a mix of blanks, animals, people and vehicles. Its
  boxes are made by a bot named `FakeDetector`. The real models can't be used with these settings, because
  they fetch each thumbnail by URL and local thumbnails aren't public.
- **Seeded images are generated placeholders,** not camera-trap photos.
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

With `config.settings.staging`, the server runs on your machine but uses the project's cloud services. Use
it for what the local setup can't do, such as running the real models.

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

| Environment | How it is deployed |
| --- | --- |
| staging | Automatically, on every merge to `main` |
| prod, bhutan | By hand, with the **Deploy to Prod / Bhutan** workflow in GitHub Actions |
| your own | With `deploy_custom.sh` |

The workflows compile the styles, collect the static files, deploy to App Engine and run the migrations.
The production one can also do a dry run, skip the migrations, or deploy without sending traffic to the
new version.

To create your own environment, with its own name and settings:

```bash
./deploy_custom.sh <your-name>-dev --use-existing-db --db-instance <YOUR-DB-INSTANCE> --full
./post_deploy_setup.sh <your-name>-dev
```

[DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) covers all of this in detail, and
[QUICK_REFERENCE.md](QUICK_REFERENCE.md) lists the common commands.

### Setting up a new GCP project

`./deploy_gcp.sh <environment> --full` sets up the database and deploys the app. It also writes a new
`.github/workflows/deploy-<environment>.yml`, so check that file before committing it. These parts are set
up separately:

1. Deploy the MegaDetector and species detection services, which run apart from App Engine.
2. Create the Cloud Storage buckets, with fine-grained permissions.
3. Create the Dropbox apps and their tokens.
4. Add the settings to Secret Manager, as listed in [CONFIGURATION.md](CONFIGURATION.md), and give the App
   Engine app the "Secret Manager Secret Accessor" role.

### Deploying a new species detection model

> These steps were written in early 2024 for the YOLOv5 model, so the Google Cloud console may look
> different now.

1. Put the trained `.pt` file in a folder with the function's `main.py`
   ([source](https://github.com/FelidaeFundConservation/wildepod.org/pull/240#issue-2080609231)) and this
   `requirements.txt`:

   ```
   yolov5==7.0.13
   functions-framework==3.5.0
   dill==0.3.7
   Pillow==9.0.1
   ```

2. In `main.py`, change the file name in `yolov5.load(FILE_NAME)` to the new `.pt` file.
3. Compress the files into a `.zip`.
4. In the Google Cloud console, open Cloud Functions, choose the species detector function and click
   **Edit**.
5. Leave the Configuration page as it is and click **Next**.
6. On the Code page, set Source code to **ZIP Upload** and choose the bucket the function already uses. It
   is under `gcf-v2-sources-...`, in the `wildepod-species-detector-...` folder that already has a
   `function-source.zip`.
7. Upload the `.zip` and click **Deploy**.

The build can take a while, and the console may show an error until it finishes. If the error is still
there after 20 minutes, check the logs.

---

## How it works

- [ANNOTATION_PIPELINE.md](ANNOTATION_PIPELINE.md): how annotations are submitted, stored and turned into
  image flags
- [VOTING_LOGIC.md](VOTING_LOGIC.md): how votes decide whether an annotation is accepted
- [CONFIGURATION.md](CONFIGURATION.md): settings and secrets

The flowcharts below give an overview. They date from 2024, so where they differ from the documents above
or the code, trust those instead.

### Image queue

How images are gathered and shown to annotators.

![Flowchart of the image queue](https://github.com/FelidaeFundConservation/wildepod.org/assets/78624502/0b860b23-459c-4586-9af4-7b490b0a126a)

### Loading an image

What is calculated and retrieved for an image that is about to be annotated.

![Flowchart of loading an image](https://github.com/FelidaeFundConservation/wildepod.org/assets/78624502/377f10a0-a711-4a1f-9c80-f6cb098b6b8d)

### Saving annotations

How annotations are saved and updated.

![Flowchart of saving annotations](https://github.com/FelidaeFundConservation/wildepod.org/assets/78624502/4ad75091-5e05-46e7-8feb-8707afc14524)

### Processing an upload

How uploads are created and processed.

![Flowchart of processing an upload](https://github.com/FelidaeFundConservation/wildepod.org/assets/78624502/ef0bf6e4-8647-4990-96ab-28c76c4fca69)

---

## License

MIT with the Commons Clause, which does not allow selling the software. See [LICENSE](LICENSE).
