#!/usr/bin/env python3
import ctypes
import hashlib
import json
import os
import select
import signal
import sqlite3
import struct
import subprocess
import sys
import time

DB_DIR = "/vaultwarden-data"
DB_PATH = DB_DIR + "/db.sqlite3"
STATE_DIR = os.environ.get("VAULTWARDEN_SYNC_STATE_DIR", "/app/backups/sync-state")
HEALTH_PATH = STATE_DIR + "/worker-health.json"
FINGERPRINT_PATH = STATE_DIR + "/local-cipher-fingerprint"
POLL_SECONDS = 4 * 60 * 60
HEARTBEAT_SECONDS = 30
DEBOUNCE_SECONDS = 3
STOP = False
CHILD = None
LAST_RESULT = "starting"
LAST_SYNC = 0

def read_fingerprint():
    h = hashlib.sha256()
    db = sqlite3.connect("file:" + DB_PATH + "?mode=ro", uri=True, timeout=10)
    try:
        db.execute("PRAGMA query_only=ON")
        for row in db.execute("SELECT uuid, updated_at, deleted_at FROM ciphers ORDER BY uuid"):
            h.update(json.dumps(row, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
            h.update(b"\n")
    finally:
        db.close()
    return h.hexdigest()

def save_fingerprint(value):
    temporary = FINGERPRINT_PATH + ".tmp"
    with open(temporary, "w", encoding="ascii") as target:
        target.write(value + "\n")
        target.flush()
        os.fsync(target.fileno())
    os.chmod(temporary, 0o600)
    os.replace(temporary, FINGERPRINT_PATH)

def heartbeat(status=None):
    value = {"checked_at": int(time.time()), "status": status or LAST_RESULT, "last_sync": LAST_SYNC}
    temporary = HEALTH_PATH + ".tmp"
    with open(temporary, "w", encoding="utf-8") as target:
        json.dump(value, target, separators=(",", ":"))
        target.flush()
        os.fsync(target.fileno())
    os.chmod(temporary, 0o600)
    os.replace(temporary, HEALTH_PATH)

def run_sync(reason):
    global CHILD, LAST_RESULT, LAST_SYNC
    print("Vaultwarden sync start: " + reason, flush=True)
    CHILD = subprocess.Popen(["python3", "/app/sync.py", "once"])
    while True:
        try:
            code = CHILD.wait(timeout=HEARTBEAT_SECONDS)
            break
        except subprocess.TimeoutExpired:
            heartbeat("running")
            if STOP:
                CHILD.terminate()
    CHILD = None
    LAST_SYNC = int(time.time())
    LAST_RESULT = "ok" if code == 0 else "error"
    heartbeat()
    print("Vaultwarden sync finished: " + LAST_RESULT, flush=True)
    return code == 0

def run_coalesced(reason, baseline):
    """Run one reconciliation and at most one bounded follow-up.

    The local Vaultwarden API writes performed by a successful sync also
    produce SQLite/inotify events. A single follow-up absorbs those writes
    (and any concurrent user edits); the updated fingerprint is then saved
    as the new watcher baseline. Queued self-generated events therefore
    compare equal and are ignored instead of recursively launching syncs.
    """
    if not run_sync(reason):
        return False, baseline
    current = read_fingerprint()
    if current != baseline:
        print(
            "Local Vaultwarden DB changed during reconciliation; running one "
            "bounded follow-up (no recursive trigger).",
            flush=True,
        )
        if not run_sync("single coalesced follow-up"):
            return False, baseline
        current = read_fingerprint()
    return True, current


def rebaseline_after_failure(baseline):
    """Back off after a failed run without repeatedly reacting to its own writes."""
    try:
        current = read_fingerprint()
        save_fingerprint(current)
        print(
            "Sync failed; watcher baseline advanced to current local metadata. "
            "A controlled retry is scheduled in 5 minutes.",
            flush=True,
        )
        return current
    except Exception as exc:
        print("Could not refresh watcher baseline after failure: " + str(exc), flush=True)
        return baseline

def stop_handler(signum, frame):
    global STOP
    STOP = True
    if CHILD and CHILD.poll() is None:
        CHILD.terminate()

def parse_inotify(fd):
    relevant = False
    while True:
        try:
            data = os.read(fd, 65536)
        except BlockingIOError:
            break
        if not data:
            break
        offset = 0
        while offset + 16 <= len(data):
            _, _, _, size = struct.unpack_from("iIII", data, offset)
            start = offset + 16
            name = data[start:start + size].split(b"\0", 1)[0].decode("utf-8", "ignore")
            if name.startswith("db.sqlite3"):
                relevant = True
            offset = start + size
    return relevant

def healthcheck():
    try:
        with open(HEALTH_PATH, "r", encoding="utf-8") as source:
            state = json.load(source)
        ok = int(time.time()) - int(state["checked_at"]) < 90
        ok = ok and os.path.isfile(STATE_DIR + "/state.json")
    except Exception:
        ok = False
    sys.exit(0 if ok else 1)

def main():
    global STOP
    if "--health" in sys.argv:
        healthcheck()
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    signal.signal(signal.SIGTERM, stop_handler)
    signal.signal(signal.SIGINT, stop_handler)
    libc = ctypes.CDLL(None, use_errno=True)
    libc.inotify_init1.argtypes = [ctypes.c_int]
    libc.inotify_init1.restype = ctypes.c_int
    libc.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
    libc.inotify_add_watch.restype = ctypes.c_int
    fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    if fd < 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))
    mask = 0x00000002 | 0x00000004 | 0x00000008 | 0x00000080 | 0x00000100 | 0x00000200
    wd = libc.inotify_add_watch(fd, os.fsencode(DB_DIR), mask)
    if wd < 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))
    poller = select.poll()
    poller.register(fd, select.POLLIN)
    baseline = read_fingerprint()
    save_fingerprint(baseline)
    heartbeat("running")
    print("Vaultwarden worker ready; watching cipher metadata and polling every four hours.", flush=True)
    ok, current = run_coalesced("startup reconciliation", baseline)
    if ok:
        baseline = current
        save_fingerprint(baseline)
        retry_at = 0
    else:
        baseline = rebaseline_after_failure(baseline)
        retry_at = time.monotonic() + 300
    next_poll = time.monotonic() + POLL_SECONDS
    event_at = None
    last_heartbeat = time.monotonic()
    while not STOP:
        now = time.monotonic()
        deadlines = [HEARTBEAT_SECONDS, max(0, next_poll - now)]
        if retry_at:
            deadlines.append(max(0, retry_at - now))
        if event_at:
            deadlines.append(max(0, event_at - now))
        timeout = int(min(deadlines) * 1000)
        events = poller.poll(timeout)
        if events and parse_inotify(fd):
            event_at = time.monotonic() + DEBOUNCE_SECONDS
        now = time.monotonic()
        if now - last_heartbeat >= HEARTBEAT_SECONDS:
            heartbeat("running")
            last_heartbeat = now
        due = now >= next_poll
        event_due = event_at is not None and now >= event_at
        retry_due = retry_at > 0 and now >= retry_at
        reason = None
        if due:
            reason = "four-hour cloud/local poll"
            next_poll = now + POLL_SECONDS
        elif event_due:
            event_at = None
            # During retry backoff, leave new local edits for the scheduled
            # retry instead of allowing a failing run to create an event storm.
            if retry_at == 0 and read_fingerprint() != baseline:
                reason = "local cipher change"
        elif retry_due:
            reason = "retry after previous sync failure"
            retry_at = 0
        if reason:
            ok, current = run_coalesced(reason, baseline)
            if ok:
                baseline = current
                save_fingerprint(baseline)
                retry_at = 0
            else:
                baseline = rebaseline_after_failure(baseline)
                retry_at = time.monotonic() + 300
            last_heartbeat = time.monotonic()
            heartbeat("running")
    os.close(fd)
    heartbeat("stopped")

if __name__ == "__main__":
    main()
