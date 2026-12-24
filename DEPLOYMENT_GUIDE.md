# WildePod Deployment Guide

How WildePod gets to Google App Engine. For everyday commands, see [QUICK_REFERENCE.md](QUICK_REFERENCE.md).
For where settings and secrets are kept, see [CONFIGURATION.md](CONFIGURATION.md).

## Table of Contents
- [Environments](#environments)
- [Deploying to staging](#deploying-to-staging)
- [Deploying to prod or Bhutan](#deploying-to-prod-or-bhutan)
- [Deploying to prod by hand](#deploying-to-prod-by-hand)
- [GitHub Actions access to GCP](#github-actions-access-to-gcp)
- [Private IP Cloud SQL Migration Guide (Cloud Run Jobs)](#private-ip-cloud-sql-migration-guide-cloud-run-jobs)
- [Troubleshooting](#troubleshooting)

## Environments

| Environment | App Engine service | App Engine file | Settings |
| --- | --- | --- | --- |
| staging | `staging` | `staging.yaml` | `config.settings.staging` |
| prod | `default` | `prod.yaml` | `config.settings.prod` |
| bhutan | `bhutan` | `bhutan.yaml` | `config.settings.bhutan` |

## Deploying to staging

Every merge to `main` runs [deploy-staging.yml](.github/workflows/deploy-staging.yml), which runs the tests,
deploys, then runs the migrations. It can also be started by hand from the Actions tab.

**Check the migration summary on the workflow run.** A failed staging migration does not fail the workflow.

## Deploying to prod or Bhutan

In the Actions tab, run **Deploy to Prod / Bhutan** ([deploy-prod.yml](.github/workflows/deploy-prod.yml)).
It does not run the tests. Its options are:

| Option | Default | What it does |
| --- | --- | --- |
| `environment` | | `prod` or `bhutan` |
| `promote` | on | Sends traffic to the new version as soon as it is deployed |
| `run_migrations` | on | Runs the migrations after the deploy |
| `dryrun` | off | Builds everything, but doesn't deploy or migrate |

Migrations run after the new version is deployed, so with `promote` on, the new code briefly serves traffic
against the old schema.

To send traffic to a version that was deployed without `promote`, or to go back to an earlier one:

```bash
gcloud app versions list --service=<service>
gcloud app services set-traffic <service> --splits=<version>=1
```

Going back to an earlier version does not undo its migrations.

## Deploying to prod by hand

`deploy_prod_safe.sh` deploys the current checkout to prod from your machine, for when the workflow can't be
used. It checks your tools, access, settings and database connection first, and stops if there are pending
migrations and you didn't pass `--migrate`. Unlike the workflow, it runs the migrations before deploying.

```bash
# Check everything without deploying
./deploy_prod_safe.sh --dry-run

# Deploy, applying any pending migrations
./deploy_prod_safe.sh --migrate
```

`./deploy_prod_safe.sh --help` lists the other options.

## GitHub Actions access to GCP

The workflows sign in with a service account key. This is already set up. To replace only the key, use the
account that is already there and follow steps 2 and 3.

To replace the account, follow all three steps. First list the roles the current account has, and give the new
one any that are missing below:

```bash
gcloud projects get-iam-policy <YOUR-PROJECT-ID> \
    --flatten="bindings[].members" \
    --filter="bindings.members:<CURRENT-ACCOUNT-EMAIL>" \
    --format="value(bindings.role)"
```

The App Engine, Cloud Build, Storage and Service Account User roles are the ones
[Google lists for deploying](https://cloud.google.com/appengine/docs/standard/roles).

1. **Create Service Account and Assign IAM Roles:**
```bash
gcloud iam service-accounts create github-deployer \
    --display-name="GitHub Actions Deployer"

# App Engine permission to deploy a new version:
gcloud projects add-iam-policy-binding <YOUR-PROJECT-ID> \
    --member="serviceAccount:github-deployer@<YOUR-PROJECT-ID>.iam.gserviceaccount.com" \
    --role="roles/appengine.deployer"

# App Engine permission to send traffic to it:
gcloud projects add-iam-policy-binding <YOUR-PROJECT-ID> \
    --member="serviceAccount:github-deployer@<YOUR-PROJECT-ID>.iam.gserviceaccount.com" \
    --role="roles/appengine.serviceAdmin"

# Cloud Build and Storage permissions (gcloud app deploy uploads the code and builds it):
gcloud projects add-iam-policy-binding <YOUR-PROJECT-ID> \
    --member="serviceAccount:github-deployer@<YOUR-PROJECT-ID>.iam.gserviceaccount.com" \
    --role="roles/cloudbuild.builds.editor"
gcloud projects add-iam-policy-binding <YOUR-PROJECT-ID> \
    --member="serviceAccount:github-deployer@<YOUR-PROJECT-ID>.iam.gserviceaccount.com" \
    --role="roles/storage.objectAdmin"

# Cloud SQL Auth Proxy permission (required for database migrations in workflows):
gcloud projects add-iam-policy-binding <YOUR-PROJECT-ID> \
    --member="serviceAccount:github-deployer@<YOUR-PROJECT-ID>.iam.gserviceaccount.com" \
    --role="roles/cloudsql.client"

# Secret Manager permission (required for accessing DB credentials secret during migrations):
gcloud projects add-iam-policy-binding <YOUR-PROJECT-ID> \
    --member="serviceAccount:github-deployer@<YOUR-PROJECT-ID>.iam.gserviceaccount.com" \
    --role="roles/secretmanager.secretAccessor"

# Cloud Run Developer permission (required if running migrations via Cloud Run Jobs on Private IP Cloud SQL):
gcloud projects add-iam-policy-binding <YOUR-PROJECT-ID> \
    --member="serviceAccount:github-deployer@<YOUR-PROJECT-ID>.iam.gserviceaccount.com" \
    --role="roles/run.developer"

# Service Account User permission (required to deploy to App Engine, and to run Cloud Run jobs, as the runtime service account):
gcloud iam service-accounts add-iam-policy-binding <YOUR-PROJECT-ID>@appspot.gserviceaccount.com \
    --member="serviceAccount:github-deployer@<YOUR-PROJECT-ID>.iam.gserviceaccount.com" \
    --role="roles/iam.serviceAccountUser"
```

2. **Create and Download Key:**
```bash
gcloud iam service-accounts keys create key.json \
    --iam-account=github-deployer@<YOUR-PROJECT-ID>.iam.gserviceaccount.com
```

3. **Add to GitHub Secrets:**
- Go to repository → Settings → Secrets
- Add secret: `GCP_SA_KEY` = contents of `key.json`

---

## Private IP Cloud SQL Migration Guide (Cloud Run Jobs)

> **Not in use.** The workflows run migrations through the Cloud SQL Auth Proxy, which needs the instance to
> have a public IP. This is the plan for moving to a private IP. Step 3 needs a Dockerfile, which this
> repository doesn't have yet.

When Cloud SQL has a **private IP only**, GitHub Actions cannot reach it over the public internet. Migrations
have to run in a **Cloud Run Job** attached to your GCP VPC connector instead.

### Overview Architecture
```
GitHub Actions Workflow ──(gcloud run jobs execute)──> Cloud Run Job (in GCP)
                                                             │
                                                    [Serverless VPC Connector]
                                                             │
                                                             ▼
                                                Cloud SQL Instance (Private IP 10.x.x.x)
```

### Step 1: Enable GCP APIs
Ensure Cloud Run and Artifact Registry (or Container Registry) APIs are enabled:
```bash
gcloud services enable run.googleapis.com artifactregistry.googleapis.com vpcaccess.googleapis.com --project=<YOUR-PROJECT-ID>
```

### Step 2: Create Artifact Registry Repository for Migration Container Images
```bash
gcloud artifacts repositories create wildepod-containers \
    --repository-format=docker \
    --location=us-west2 \
    --description="WildePod application container images" \
    --project=<YOUR-PROJECT-ID>
```

### Step 3: Build & Push Container Image to Artifact Registry
Build your application container image (which contains the Django codebase and dependencies) and push it to GCP:
```bash
# Configure Docker authentication
gcloud auth configure-docker us-west2-docker.pkg.dev --quiet

# Build container image
docker build -t us-west2-docker.pkg.dev/<YOUR-PROJECT-ID>/wildepod-containers/wildepod-app:latest .

# Push image
docker push us-west2-docker.pkg.dev/<YOUR-PROJECT-ID>/wildepod-containers/wildepod-app:latest
```

### Step 4: Create the Cloud Run Job
Create the Cloud Run Migration Job for your target environment (e.g. `prod` or `staging`), attaching it to your VPC Access Connector and Cloud SQL instance:

```bash
gcloud run jobs create migrate-prod-job \
    --image=us-west2-docker.pkg.dev/<YOUR-PROJECT-ID>/wildepod-containers/wildepod-app:latest \
    --command=python \
    --args="manage.py,migrate,--settings=config.settings.prod" \
    --region=us-west2 \
    --vpc-connector=simple \
    --set-cloudsql-instances=<YOUR-PROJECT-ID>:us-west2:<YOUR-DB-INSTANCE> \
    --set-env-vars="GOOGLE_CLOUD_PROJECT=<YOUR-PROJECT-ID>,SETTINGS_NAME=django_settings" \
    --project=<YOUR-PROJECT-ID>
```

### Step 5: Update GitHub Actions Workflow
In `.github/workflows/deploy-prod.yml`, replace the Cloud SQL Auth Proxy migration steps in the `migrate` job with a direct Cloud Run Job invocation:

```yaml
  migrate:
    name: Run Migrations (${{ inputs.environment }})${{ inputs.dryrun && ' (dry run)' || '' }}
    needs: deploy
    if: ${{ inputs.run_migrations && !inputs.dryrun }}
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Authenticate to GCP
        uses: google-github-actions/auth@v2
        with:
          credentials_json: ${{ secrets.GCP_SA_KEY }}

      - name: Set up gcloud
        uses: google-github-actions/setup-gcloud@v2

      - name: Execute Cloud Run Migration Job
        run: |
          JOB_NAME="migrate-${{ inputs.environment }}-job"
          echo "Triggering Cloud Run Migration Job: ${JOB_NAME}"
          gcloud run jobs execute "${JOB_NAME}" \
            --region=${{ env.GCP_REGION }} \
            --project=${{ env.GCP_PROJECT_ID }} \
            --wait
```

---

## Troubleshooting

**502 Bad Gateway.** Read the service's logs. Common causes are a missing variable in the settings secret and a
wrong database connection.

**Static files not loading.** The workflows compile the styles and collect the static files on every deploy,
so check those steps in the workflow run and deploy again.

**Authentication or database connection errors on your machine.** See
"Running against the cloud services" in the [README](README.md#running-against-the-cloud-services).

**Migration errors.** With the proxy running, as in the README, list what has been applied:

```bash
export GOOGLE_CLOUD_PROJECT=<YOUR-PROJECT-ID>
export USE_CLOUD_SQL_AUTH_PROXY=True
uv run manage.py showmigrations --settings=config.settings.<environment>
```
