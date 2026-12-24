# Quick Reference

Commands for looking after the deployed site. To deploy, see [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md).

The App Engine services are `staging`, `default` (prod) and `bhutan`. Sign in first:

```bash
gcloud auth login
gcloud auth application-default login
gcloud config set project <YOUR-PROJECT-ID>
```

## Logs

```bash
# Follow the logs
gcloud app logs tail --service=<service>

# Recent errors
gcloud app logs read --service=<service> --level=error --limit=50
```

## Services and versions

```bash
gcloud app services list
gcloud app versions list --service=<service>
gcloud app instances list --service=<service>

# Open the site
gcloud app browse --service=<service>
```

## Database

```bash
# Connect: run the proxy, then psql in another terminal
cloud-sql-proxy --port 5440 <YOUR-PROJECT-ID>:us-west2:<YOUR-DB-INSTANCE>
psql "host=127.0.0.1 port=5440 dbname=<database> user=<user>"

gcloud sql databases list --instance=<YOUR-DB-INSTANCE>

# Backups
gcloud sql backups list --instance=<YOUR-DB-INSTANCE>
gcloud sql backups create --instance=<YOUR-DB-INSTANCE>
```

> **Warning:** restoring a backup overwrites the whole instance, including every database on it.

```bash
gcloud sql backups restore <BACKUP-ID> --restore-instance=<YOUR-DB-INSTANCE>
```

## Cloud console

- [App Engine](https://console.cloud.google.com/appengine)
- [Cloud SQL](https://console.cloud.google.com/sql)
- [Storage](https://console.cloud.google.com/storage)
- [Secret Manager](https://console.cloud.google.com/security/secret-manager)
- [Logs](https://console.cloud.google.com/logs)
