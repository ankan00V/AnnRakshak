#!/bin/sh
# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

# Nightly copies of everything a district office could not get back: the
# database (every farmer, case, verdict and alert) and the photographs behind
# the cases. docker-compose.yml runs this in the `backup` service, on the
# Postgres image so pg_dump always matches the server's version.
#
#   backup.sh                     wait for BACKUP_AT each day and back up then
#   backup.sh once                back up now, once
#   backup.sh restore-db FILE     load a dump into the (emptied) database
#   backup.sh restore-photos DAY  put a day's photographs back into /data/uploads
#
# What lands in BACKUP_DIR (a volume of its own, or a host path that is itself
# copied off the machine: a backup on the disk it protects is not one):
#
#   db/annrakshak-YYYYMMDD-HHMMSS.dump  pg_dump custom format, for pg_restore
#   photos/YYYYMMDD/                   that night's uploads/, as it was
#
# Each night's photographs folder is a full copy, but a photograph already
# saved the night before is a hard link to the same file rather than a second
# copy, so thirty nights of thousands of photographs cost little more than one.
# A photograph that was deleted (a farmer who erased their account) is left
# out of the new night and disappears from the backups when the last night that
# held it is pruned: BACKUP_KEEP_DAYS after the erasure, and the same is true
# of the database dumps. That is the retention the DPDP erasure promise relies
# on, so keep it short and say what it is.
#
# Connection: the usual PGHOST, PGUSER, PGPASSWORD and PGDATABASE.

set -eu
# A dump is every farmer's phone number and field, and the photographs are
# theirs too. Everything written here is for the account that runs this script
# and nobody else who can log in to the machine.
umask 077
# A step that fails returns its failure explicitly (`|| return 1`) rather than
# relying on -e, which the shell switches off inside `once || ...`: a failed
# pg_dump must never be followed by a "last-success" stamp.

BACKUP_DIR="${BACKUP_DIR:-/backups}"
PHOTO_DIR="${PHOTO_DIR:-/data/uploads}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
AT="${BACKUP_AT:-02:30}"

say() { echo "backup: $*"; }

lock_up() {
    # The umask covers what is made from now on; this also closes folders an
    # earlier version left open to every account on the machine, and BACKUP_DIR
    # itself, which Docker makes. Storage that has no permissions to set (some
    # network shares) is said out loud and still gets its backup.
    mkdir -p "$BACKUP_DIR/db" "$BACKUP_DIR/photos" || return 1
    chmod 700 "$BACKUP_DIR" "$BACKUP_DIR/db" "$BACKUP_DIR/photos" ||
        say "WARNING: could not make $BACKUP_DIR private; check who can read it"
}

dump_db() {
    out="$BACKUP_DIR/db/annrakshak-$(date +%Y%m%d-%H%M%S).dump"
    # Written beside its final name and moved into place, so a dump cut off
    # halfway (a full disk, a restart) is never mistaken for a good one.
    pg_dump --format=custom --no-owner --file="$out.part" || { rm -f "$out.part"; return 1; }
    mv "$out.part" "$out" || return 1
    say "database -> $out"
}

snapshot_photos() {
    day="$(date +%Y%m%d)"
    new="$BACKUP_DIR/photos/$day"
    prev="$(ls -1d "$BACKUP_DIR"/photos/2* 2>/dev/null | grep -v "/$day\$" | tail -n 1 || true)"
    mkdir -p "$new" || return 1
    [ -d "$PHOTO_DIR" ] || { say "no $PHOTO_DIR yet; nothing to copy"; return 0; }

    # Every photograph present now: linked from the previous night when it is
    # the same file, copied when it is new or changed.
    (cd "$PHOTO_DIR" && find . -type f) | while IFS= read -r f; do
        dest="$new/$f"
        [ -e "$dest" ] && ! [ "$PHOTO_DIR/$f" -nt "$dest" ] && continue
        mkdir -p "$(dirname "$dest")" && rm -f "$dest" || exit 1
        if [ -n "$prev" ] && [ -f "$prev/$f" ] && ! [ "$PHOTO_DIR/$f" -nt "$prev/$f" ]; then
            ln "$prev/$f" "$dest" || exit 1
        else
            cp -p "$PHOTO_DIR/$f" "$dest" || exit 1
        fi
    done || return 1
    # A run earlier the same day may hold a photograph deleted since.
    (cd "$new" && find . -type f) | while IFS= read -r f; do
        [ -e "$PHOTO_DIR/$f" ] || rm -f "$new/$f"
    done
    say "photographs -> $new ($(find "$new" -type f | wc -l | tr -d ' ') files)"
}

prune() {
    # By age of the file, not its name: the date in a name is only a label.
    find "$BACKUP_DIR/db" -maxdepth 1 -name 'annrakshak-*.dump' -mtime +"$KEEP_DAYS" -exec rm -f {} + 2>/dev/null || true
    find "$BACKUP_DIR/db" -maxdepth 1 -name '*.part' -mtime +0 -exec rm -f {} + 2>/dev/null || true
    for d in "$BACKUP_DIR"/photos/2*; do
        [ -d "$d" ] || continue
        if [ -n "$(find "$d" -maxdepth 0 -mtime +"$KEEP_DAYS")" ]; then
            rm -rf "$d"
            say "pruned $d"
        fi
    done
}

once() {
    lock_up || { say "FAILED: cannot write to $BACKUP_DIR"; return 1; }
    dump_db || { say "FAILED: database dump"; return 1; }
    snapshot_photos || { say "FAILED: photographs"; return 1; }
    prune
    # What the service's health check reads: a backup that silently stopped
    # is found the day it is needed, which is the worst day to find it.
    date +%s > "$BACKUP_DIR/last-success"
}

loop() {
    say "nightly at $AT ($(date +%Z)), keeping $KEEP_DAYS days in $BACKUP_DIR"
    # A machine that was down at BACKUP_AT, or a first start, backs up now
    # rather than waiting a day with nothing saved.
    if [ -z "$(find "$BACKUP_DIR" -maxdepth 1 -name last-success -mmin -1500 2>/dev/null)" ]; then
        once || say "trying again at $AT"
    fi
    while :; do
        if [ "$(date +%H:%M)" = "$AT" ]; then
            once || say "trying again tomorrow at $AT"
            sleep 61
        fi
        sleep 30
    done
}

case "${1:-loop}" in
    loop) loop ;;
    once) once || exit 1 ;;
    restore-db)
        file="${2:?which dump? ls $BACKUP_DIR/db}"
        # --clean drops each object before recreating it, so this replaces
        # what the database holds rather than merging into it.
        pg_restore --clean --if-exists --no-owner --dbname="${PGDATABASE:-annrakshak}" "$file"
        say "database restored from $file"
        ;;
    restore-photos)
        src="$BACKUP_DIR/photos/${2:?which night? ls $BACKUP_DIR/photos}"
        [ -d "$src" ] || { say "no such night: $src"; exit 1; }
        mkdir -p "$PHOTO_DIR"
        cp -pR "$src/." "$PHOTO_DIR/"
        # In the container this runs as root; the app runs as its own user
        # (Dockerfile, uid 10001) and must be able to delete these again
        # when a farmer erases their account.
        if [ "$(id -u)" = 0 ]; then chown -R "${APP_UID:-10001}:${APP_UID:-10001}" "$PHOTO_DIR"; fi
        say "photographs restored from $src"
        ;;
    *) echo "usage: backup.sh [loop|once|restore-db FILE|restore-photos YYYYMMDD]" >&2; exit 2 ;;
esac
