"""Encrypted Postgres backups to S3-compatible storage (AWS S3, Cloudflare R2, DigitalOcean Spaces, Backblaze B2).

pg_dump streams through age into a multipart upload, so the dump is encrypted before it leaves the run and never
touches the sandbox disk. Callables only holds age's public key: anyone who gets a download link, the bucket or the
storage key gets a file they can't open. Restoring needs the private key, which stays with you.

Objects live at db-backups/YYYY/MM/DD/backup_<UTC timestamp>.dump.age.
"""
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from callables import Group

PREFIX = "db-backups"
SUFFIX = ".dump.age"

backups = Group(
    "backups",
    title="Database backups",
    description="Encrypted Postgres backups in S3-compatible storage, with retention and short-lived download links.",
    secrets=["BACKUP_S3_KEY", "BACKUP_S3_SECRET", "BACKUP_S3_BUCKET"],
)

# 16 MB parts, two in flight: memory stays around 50 MB whatever the database's size
UPLOAD_CONFIG = TransferConfig(multipart_chunksize=16 * 1024 * 1024, max_concurrency=2)


def _storage():
    client = boto3.client(
        "s3",
        endpoint_url=os.environ.get("BACKUP_S3_ENDPOINT") or None,  # leave unset for AWS S3
        region_name=os.environ.get("BACKUP_S3_REGION") or None,
        aws_access_key_id=os.environ["BACKUP_S3_KEY"],
        aws_secret_access_key=os.environ["BACKUP_S3_SECRET"],
        config=Config(signature_version="s3v4"),
    )
    return client, os.environ["BACKUP_S3_BUCKET"]


def _recipients() -> list[str]:
    """age public keys (age1...) or SSH public keys, one per line or comma-separated."""
    keys = [k.strip() for k in re.split(r"[,\n]", os.environ.get("BACKUP_AGE_RECIPIENTS", "")) if k.strip()]
    if not keys:
        raise ValueError("Set BACKUP_AGE_RECIPIENTS to your age public key (age1...). Backups are never saved unencrypted.")
    return keys


def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"{name} isn't installed. Add it to apt.txt.")
    return path


def _list_backups(client, bucket: str) -> list[dict]:
    """Every backup object, newest first."""
    objects = []
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=f"{PREFIX}/"):
        objects += [o for o in page.get("Contents", []) if o["Key"].endswith(SUFFIX)]
    return sorted(objects, key=lambda o: o["LastModified"], reverse=True)


def _mb(size: int) -> float:
    return round(size / (1024 * 1024), 1)


@backups.deploy(title="Back up now", secrets=["DATABASE_URL", "BACKUP_AGE_RECIPIENTS"], timeout=900)
def run(retention_days: int = 14) -> dict:
    """Saves an encrypted backup of the database and deletes backups older than the retention period.

    The newest backup is always kept, whatever its age.
    """
    if retention_days < 1:
        raise ValueError("Retention days must be at least 1.")
    pg_dump, age = _tool("pg_dump"), _tool("age")
    age_args = [arg for key in _recipients() for arg in ("-r", key)]

    client, bucket = _storage()
    now = datetime.now(timezone.utc)
    key = f"{PREFIX}/{now:%Y/%m/%d}/backup_{now:%Y%m%dT%H%M%SZ}{SUFFIX}"

    print(f"Dumping to {key}")
    started = time.monotonic()
    # stderr to files, not pipes: a full pipe would stall a process while we're busy reading stdout
    with tempfile.TemporaryFile() as dump_err, tempfile.TemporaryFile() as age_err:
        dump = subprocess.Popen([pg_dump, "--format=custom", os.environ["DATABASE_URL"]],
                                stdout=subprocess.PIPE, stderr=dump_err)
        enc = subprocess.Popen([age, *age_args], stdin=dump.stdout, stdout=subprocess.PIPE, stderr=age_err)
        dump.stdout.close()  # age owns it now; pg_dump gets SIGPIPE if age dies
        try:
            client.upload_fileobj(enc.stdout, bucket, key, Config=UPLOAD_CONFIG)
        except BaseException:
            dump.kill()
            enc.kill()
            raise
        finally:
            enc.stdout.close()
            failed = [(name, err) for name, proc, err in (("pg_dump", dump, dump_err), ("age", enc, age_err))
                      if proc.wait() != 0]
        if failed:
            client.delete_object(Bucket=bucket, Key=key)
            for name, err in failed:
                err.seek(0)
                print(f"{name}: {err.read().decode(errors='replace')}")
            raise RuntimeError(f"The backup failed in {failed[0][0]}. Nothing was saved.")

    size = client.head_object(Bucket=bucket, Key=key)["ContentLength"]
    print(f"Uploaded {_mb(size)} MB in {time.monotonic() - started:.0f}s")

    cutoff = now - timedelta(days=retention_days)
    expired = [o["Key"] for o in _list_backups(client, bucket)[1:] if o["LastModified"] < cutoff]
    for start in range(0, len(expired), 1000):
        client.delete_objects(Bucket=bucket, Delete={"Objects": [{"Key": k} for k in expired[start:start + 1000]]})
    for k in expired:
        print(f"Deleted {k}")

    return {
        "Backup": key,
        "Size (MB)": _mb(size),
        "Took (seconds)": round(time.monotonic() - started),
        "Old backups deleted": len(expired),
        "Kept for (days)": retention_days,
    }


@backups.deploy(title="Latest backup")
def latest(link_minutes: int = 15) -> str:
    """A short-lived download link for the most recent backup, with how to decrypt and restore it."""
    if not 1 <= link_minutes <= 240:
        raise ValueError("Link minutes must be between 1 and 240 (4 hours).")
    client, bucket = _storage()
    found = _list_backups(client, bucket)
    if not found:
        raise ValueError("There are no backups yet. Run \"Back up now\" first.")

    newest = found[0]
    name = newest["Key"].rsplit("/", 1)[-1]
    url = client.generate_presigned_url(
        "get_object", Params={"Bucket": bucket, "Key": newest["Key"]}, ExpiresIn=link_minutes * 60,
    )
    return (
        "# Latest backup\n\n"
        f"**[Download {name}]({url})** ({_mb(newest['Size'])} MB)\n\n"
        f"- Taken: {newest['LastModified']:%Y-%m-%d %H:%M} UTC\n"
        f"- Link works for {link_minutes} minute{'s' if link_minutes != 1 else ''}\n"
        "- Encrypted: it needs your age private key to open\n\n"
        "## Restore\n\n"
        "```\n"
        f"age -d -i key.txt -o backup.dump {name}\n"
        "pg_restore -d <target_db_url> --clean --if-exists --no-owner backup.dump\n"
        "```\n"
    )


@backups.deploy(name="list", title="List backups")
def list_backups(days: int = 30) -> list[dict]:
    """Every backup taken in the last N days, newest first."""
    client, bucket = _storage()
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    return [
        {
            "Taken (UTC)": o["LastModified"].strftime("%Y-%m-%d %H:%M"),
            "Size (MB)": _mb(o["Size"]),
            "File": o["Key"].rsplit("/", 1)[-1],
            "Path": o["Key"],
        }
        for o in _list_backups(client, bucket)
        if o["LastModified"] >= cutoff
    ]
