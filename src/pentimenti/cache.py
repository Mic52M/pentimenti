"""Results of base runs and test maps, kept between invocations so that a second run on the same base
only runs head."""
import gzip
import hashlib
import json
import os
import re
import time

KEEP, LIMIT = 40, 2 << 30           # entries, bytes
# Variables that change from one shell to the next without changing what a program does.
NOISY = re.compile(r"^(PWD|OLDPWD|SHLVL|_|TERM.*|COLUMNS|LINES|SSH_.*|DISPLAY|TMUX.*|ITERM.*|COLORTERM|LS_COLORS|"
                   r"PS\d|HIST.*|CLAUDE.*|ANTHROPIC.*|MallocNanoZone|__CF.*|XPC.*|SECURITYSESSIONID|LaunchInstanceID|"
                   r"GITHUB_(RUN|JOB|ACTION|STEP|SHA|REF|HEAD|BASE|EVENT|OUTPUT|STATE|ENV|PATH).*|RUNNER_.*|PENTIMENTI_.*)$")


def folder():
    return os.environ.get("PENTIMENTI_CACHE") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "pentimenti")


def key(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:32]


def env_key():
    return key(sorted((k, v) for k, v in os.environ.items() if not NOISY.match(k)))


def load(k):
    p = os.path.join(folder(), k + ".json.gz")
    try:
        with gzip.open(p, "rt", encoding="utf8") as f:
            got = json.load(f)
        os.utime(p)
        return got
    except (OSError, ValueError, EOFError):
        return None


def save(k, obj):
    d = folder()
    try:
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, f".{k}.{os.getpid()}")
        # For this user only: it holds what the tests exchange
        private = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(private, "wb") as raw, gzip.open(raw, "wt", encoding="utf8", compresslevel=3) as f:
            json.dump(obj, f)
        os.replace(tmp, os.path.join(d, k + ".json.gz"))
        prune(d)
    except OSError:
        pass            # a cache that cannot be written only makes the next run slower


def prune(d):
    files = sorted((os.path.join(d, f) for f in os.listdir(d) if f.endswith(".json.gz")),
                   key=os.path.getmtime, reverse=True)
    total = 0
    for i, p in enumerate(files):
        total += os.path.getsize(p)
        if i >= KEEP or total > LIMIT:
            os.unlink(p)


def age(seconds):
    m = int(seconds // 60)
    return "less than a minute" if m < 1 else f"{m} minute{'s' * (m != 1)}" if m < 120 else f"{m // 60} hours"


def now():
    return time.time()
