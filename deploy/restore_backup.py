#!/usr/bin/env python3
import argparse
import hashlib
import hmac
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory


_ARCHIVES = ("core.dump.age", "artifacts.tar.gz.age")
_EMPTY_DATABASE = """
SELECT NOT EXISTS (
    SELECT 1 FROM pg_namespace
    WHERE nspname NOT IN ('public','information_schema') AND nspname !~ '^pg_'
) AND NOT EXISTS (
    SELECT 1 FROM pg_class WHERE relnamespace='public'::regnamespace
) AND NOT EXISTS (
    SELECT 1 FROM pg_proc WHERE pronamespace='public'::regnamespace
) AND NOT EXISTS (
    SELECT 1 FROM pg_type WHERE typnamespace='public'::regnamespace
) AND NOT EXISTS (
    SELECT 1 FROM pg_extension WHERE extname<>'plpgsql'
)
"""


def stage_archives(snapshot, manifest, stage):
    checksums = {}
    for line in manifest.read_text(encoding="ascii").splitlines():
        match = re.fullmatch(r"([a-f0-9]{64})  (core\.dump\.age|artifacts\.tar\.gz\.age)", line)
        if not match or match[2] in checksums:
            raise ValueError("The approved checksum manifest has invalid entries.")
        checksums[match[2]] = match[1]
    if set(checksums) != set(_ARCHIVES):
        raise ValueError("The approved checksum manifest must cover both archives.")
    for name in _ARCHIVES:
        encrypted = stage / name
        shutil.copyfile(snapshot / name, encrypted)
        with encrypted.open("rb") as staged:
            checksum = hashlib.file_digest(staged, "sha256").hexdigest()
        if not hmac.compare_digest(checksum, checksums[name]):
            raise ValueError("A backup archive differs from the approved checksum.")


def safe_members(archive):
    paths = set()
    members = []
    for member in archive:
        path = PurePosixPath(member.name)
        if path.is_absolute() or ".." in path.parts or re.search(r"[\\:\x00]", member.name):
            raise ValueError("An artifact archive path leaves the restore directory.")
        if not (member.isdir() or member.isfile()):
            raise ValueError("The artifact archive contains a link or a special file.")
        if path == PurePosixPath("."):
            if member.isdir():
                continue
            raise ValueError("The artifact archive root is not a directory.")
        if path == PurePosixPath("recovery-hold") and member.isfile():
            continue
        if path in paths or (path.parts and path.parts[0] == "recovery-hold"):
            raise ValueError("The artifact archive contains a duplicate path or an invalid hold marker.")
        paths.add(path)
        members.append(member)
    return members


def restore(snapshot, manifest, identity, target, database):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,62}", database):
        raise ValueError("Set PGDATABASE to the dedicated restore database name.")
    if not target.is_dir() or target.is_symlink() or any(target.iterdir()):
        raise ValueError("The private restore directory must be an empty dedicated directory.")
    result = subprocess.run(
        ["psql", "-XAt", "--set", "ON_ERROR_STOP=1", "--dbname", database, "--command", _EMPTY_DATABASE],
        capture_output=True, check=True, text=True,
    )
    if result.stdout.strip() != "t":
        raise ValueError("The target database already contains objects.")
    with TemporaryDirectory(prefix="faheem-restore-") as directory:
        stage = Path(directory)
        stage_archives(snapshot, manifest, stage)
        for name in _ARCHIVES:
            subprocess.run(
                ["age", "--decrypt", "--identity", str(identity), "--output", str(stage / name.removesuffix(".age")),
                 str(stage / name)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
            )
        with tarfile.open(stage / "artifacts.tar.gz", mode="r:gz") as archive:
            members = safe_members(archive)
            (target / "recovery-hold").touch(mode=0o600, exist_ok=False)
            archive.extractall(target, members=members, filter="data")
        subprocess.run(
            ["pg_restore", "--dbname", database, "--no-owner", "--no-acl", "--single-transaction",
             "--exit-on-error", str(stage / "core.dump")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
        )


def main():
    parser = argparse.ArgumentParser(description="Restore approved Faheem archives into an isolated recovery target.")
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--approved-checksums", required=True, type=Path)
    parser.add_argument("--age-identity", required=True, type=Path)
    parser.add_argument("--artifacts", required=True, type=Path)
    args = parser.parse_args()
    try:
        restore(args.snapshot, args.approved_checksums, args.age_identity, args.artifacts, os.environ.get("PGDATABASE", ""))
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    except (OSError, EOFError, subprocess.CalledProcessError, tarfile.TarError):
        parser.exit(1, "Restore failed. Keep the recovery hold active and inspect the isolated target.\n")
    print("Archives restored. The recovery hold is active.")


if __name__ == "__main__":
    main()
