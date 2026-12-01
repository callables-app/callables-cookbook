# Database backups

Encrypted Postgres backups to any S3-compatible storage (AWS S3, Cloudflare R2, DigitalOcean Spaces, Backblaze B2), with retention and short-lived download links. Guide: [Encrypted Postgres backups to S3 with Python](https://callables.app/blog/postgres-backups-to-s3).

`pg_dump` streams through [age](https://age-encryption.org) into a multipart upload, so the backup is encrypted before it leaves the run and never touches the sandbox disk. Callables only holds your **public** key. A leaked download link, bucket or storage key gives someone a file they can't open. Restoring needs the private key, which stays with you.

| Callable | What it does |
|---|---|
| **Back up now** | Dumps the database, encrypts it, uploads it, and deletes backups older than **Retention days** (the newest is always kept). Schedule it daily in the web app |
| **Latest backup** | A download link for the newest backup that works for **Link minutes** (15 by default, 240 at most), with the restore commands |
| **List backups** | Every backup from the last N days, newest first |

## Setup

1. Make a key pair on your own machine: `age-keygen -o backup-key.txt`. It prints the public key (`age1...`). Keep `backup-key.txt` in your password manager, not in Callables or the repo. An SSH public key (`ssh-ed25519 ...`) works too.
2. Make a private bucket and an access key limited to it.
3. Set the secrets:

| Secret | Value |
|---|---|
| `DATABASE_URL` | `postgresql://user:password@host:5432/db`. A read-only role is enough |
| `BACKUP_AGE_RECIPIENTS` | The public key. Several, comma-separated, to give each of them a key that opens the backups |
| `BACKUP_S3_KEY`, `BACKUP_S3_SECRET` | The bucket's access key |
| `BACKUP_S3_BUCKET` | The bucket's name |
| `BACKUP_S3_ENDPOINT` | Leave unset for AWS. R2: `https://<account id>.r2.cloudflarestorage.com`. Spaces: `https://nyc3.digitaloceanspaces.com` |
| `BACKUP_S3_REGION` | AWS: the bucket's region. R2: `auto`. Spaces: `nyc3` (or yours) |

`pg_dump` comes from Debian's `postgresql-client` (version 17), which backs up servers up to Postgres 17.

## Restore

```
age -d -i backup-key.txt -o backup.dump backup_20261128T030000Z.dump.age
pg_restore -d <target_db_url> --clean --if-exists --no-owner backup.dump
```

Restore into a scratch database every so often. A backup you've never restored is a guess.

## Keep it locked down

- **Latest backup** stays private when deployed. Share **List backups** if others need to see that backups run.
- Turn on versioning or object lock on the bucket if you want backups to survive a leaked storage key. The access key can delete objects, because retention deletes them.
