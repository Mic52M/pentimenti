"""Masks for values that are random by construction. Everything else is learned from two runs.

A time is masked too, since the clock ticks while the tests run, but what it was is kept with the text: compare.py
compares the times on their own, allowing for the seconds that passed."""
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache

_DT = r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?: ?[+-]\d\d:?\d\d|Z)?"
_MON = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_M, _D = "(?:" + "|".join(_MON) + ")", "(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)"
# As protocols and logs write them: web and mail headers, C's asctime, a web server's log, AWS signatures
_PROTOCOL = (rf"\b{_D}[a-z]*, \d\d?[ -]{_M}[ -](?:\d{{4}}|\d\d) \d\d:\d\d:\d\d (?:GMT|UTC|[+-]\d{{4}})",
             rf"\b{_D} {_M} [ \d]\d \d\d:\d\d:\d\d \d{{4}}\b",
             rf"\b\d\d/{_M}/\d{{4}}:\d\d:\d\d:\d\d [+-]\d{{4}}",
             r"\b20\d{6}T\d{6}Z\b")
_DT_TIME = r"\b\d\d:\d\d:\d\d\.\d{3,9}\b"
_SPLIT_TIME = r"\b\d\d?:\d\d:\d\d\.<[^<>]{1,200}>\d{3,6}(?!\d)"     # 10:36:35.<small>009</small>
_HOUR = r"\b20\d\d-[01]\d-[0-3]\dT[0-2]\d\b(?!:?\d)"         # 2026-12-29T10, a key to count by the hour
_PEM = r"(-----BEGIN [A-Z0-9 ]+-----)[\s\S]*?(-----END )"
_FOLDER = r"((?:/private)?/var/folders/)[^/\s'\",)]+/[^/\s'\",)]+/[A-Z]/[^/\s'\",)]+"       # macOS
# In names of files and addresses: 20261222115204, 20261222_115204, 20261222-115204
_JOINED = (r"(?<![0-9A-Za-z.])20\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])[-_T]?(?:[01]\d|2[0-3])[0-5]\d[0-5]\d"
           r"(?![0-9A-Za-z])")
# As people and strftime write them, when they go down to the second: a day alone, or hours and minutes, stay as text
_CLOCK = r"\d\d?:\d\d:\d\d(?: ?[AaPp]\.?[Mm]\b\.?)?"
_WRITTEN = (rf"\b\d\d?/\d\d?/(?:\d{{4}}|\d\d),? {_CLOCK}", rf"\b\d{{4}}/\d\d/\d\d {_CLOCK}",
            rf"\b{_M}[a-z]*\.? \d\d?,? \d{{4}},? (?:at )?{_CLOCK}", rf"\b\d\d?[ -]{_M}[a-z]*\.?[ -]\d{{4}},? {_CLOCK}")
# Password hashes, as Django, Werkzeug, passlib and crypt write them. The salt and the digest are random; the algorithm
# and its cost are not, and a weaker one is a change to see.
_S = r"""[^\s$"',\\]+"""
_PASSWORDS = [
    (rf"((?:\bargon2)?\$argon2(?:id|i|d)\$v=\d+\$m=\d+,t=\d+,p=\d+\$){_S}\${_S}", r"\1<hash>"),
    (rf"(\bpbkdf2_\w+\$\d+\$|\$pbkdf2(?:-\w+)?\$\d+\$|\bpbkdf2:\w+(?::\d+)?\$|\bscrypt:\d+:\d+:\d+\$){_S}\${_S}", r"\1<hash>"),
    (rf"(\bscrypt\$\d+\$){_S}(\$\d+\$\d+\$){_S}", r"\1<hash>\2<hash>"),
    (r"(\$2[abxy]\$\d\d\$)[./A-Za-z0-9]{53}", r"\1<hash>"),
    (rf"(\$[56]\$(?:rounds=\d+\$)?){_S}\$[./A-Za-z0-9]{{43,86}}", r"\1<hash>"),
    (rf"(\b(?:md5|sha1)\$){_S}\$[0-9a-f]{{32,40}}\b", r"\1<hash>")]
_RULES = [(re.compile(p), s) for p, s in [
    # A key or a certificate, whole: cut into words, a random one gives another number of them each time
    (_PEM, r"\1<blob>\2"),
    (r"base64,[A-Za-z0-9+/=]+", "base64,<blob>"),
    (r"(Message-ID[^<\n]{0,8}<)[^>]+", r"\1msgid"),
    (r"(?<![0-9A-Za-z])0x[0-9a-f]{6,}", "<addr>"),
    (r"\bs\d+_x\d+\b", "<savepoint>"),
    (r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "<uuid>"),
    (r"datetime\.(?:datetime|time)\([^()]*(?:\([^()]*\)[^()]*)*\)", "<time>"),
    *((p, "<time>") for p in _PROTOCOL + (_JOINED,) + _WRITTEN),
    (_DT, "<time>"),
    (_SPLIT_TIME, "<time>"),
    (_HOUR, "<time>"),
    (_DT_TIME, "<time>"),     # a time of day to the microsecond comes from a clock
    # Epoch seconds or milliseconds; not the decimals of a number, such as 4.1734567890
    (r"(?<!\d\.)\b1[6-9]\d{8}(?:\d{3})?(?:\.\d+)?\b", "<timestamp>"),
    *((p, s) for p, s in _PASSWORDS),
    (r":1[a-zA-Z0-9]{5}:(?=[\w-]{16,})", ":<time>:"),
    (r"(:<time>:)[\w-]{20,}", r"\1<token>"),
    (r'(File "[^"]+", line )\d+', r"\1<n>"),
    # A temporary folder: its root, and the folder made in it for the run, vary; what follows names the file
    (_FOLDER, r"\1<tmp>"),
    (r"(/tmp/)[^/\s'\",)]+", r"\1<tmp>"),
    (r"(<tmp>/(?:[^/\s'\",)]+/)*?)pytest-\d+\b", r"\1pytest-<n>"),
    (r"\btmp[a-z0-9_]{8}\b", "tmp<random>"),          # names made by tempfile, anywhere
]]
# What a text must hold for a rule to find anything in it. Looking for that takes a tenth of the time of the rule, and a
# test suite records hundreds of megabytes. Rules not named here always run.
_NEEDS = {**dict.fromkeys(_PROTOCOL[:3] + _WRITTEN + (_DT, _DT_TIME), "a clock"),
          **{p: need for (p, _), need in zip(_PASSWORDS, ("argon2", ("pbkdf2", "scrypt:"), "scrypt$", "$2", "$", ("md5$", "sha1$")))},
          _PEM: "-----BEGIN ", _FOLDER: "/var/folders/", r"(/tmp/)[^/\s'\",)]+": "/tmp/",
          r"base64,[A-Za-z0-9+/=]+": "base64,", r"(?<![0-9A-Za-z])0x[0-9a-f]{6,}": "0x", r"\bs\d+_x\d+\b": "_x",
          r"(Message-ID[^<\n]{0,8}<)[^>]+": "Message-ID", r"(:<time>:)[\w-]{20,}": ":<time>:",
          r'(File "[^"]+", line )\d+': 'File "', r"\btmp[a-z0-9_]{8}\b": "tmp",
          r"datetime\.(?:datetime|time)\([^()]*(?:\([^()]*\)[^()]*)*\)": "datetime.",
          r"(<tmp>/(?:[^/\s'\",)]+/)*?)pytest-\d+\b": "pytest-"}
_A_CLOCK = re.compile(r"\d:\d\d")
_RULES = [(rx, s, _NEEDS.get(rx.pattern)) for rx, s in _RULES]
assert len(_NEEDS) == sum(need is not None for _, _, need in _RULES)
# From the start of the word only: tried from each of its letters, one of 80,000 took 20 seconds.
_NUMERIC = re.compile(_JOINED)
# The signature of a value signed with itsdangerous or of a JWT: random by its place, even when no digit falls in it
_SIGNATURE = re.compile(r"(\.<time>\.|\beyJ[\w-]+\.eyJ[\w-]+\.)[\w-]{20,}")
_SIGNED = re.compile(r"\.?(?:<token>|(?<![\w-])[\w-]+):<time>(?=:<token>)")
_WORD = re.compile(r"[\w-]{16,}")
# Base64 of random bytes, such as a secret sealed with libsodium, whose randomness the recorder cannot pin.
# Masked whole: its + and / fall at random, so the word rule below would cut it into a random number of parts.
_B64 = re.compile(r"(?<![\w+/=-])[A-Za-z0-9+/]{32,}={0,2}(?![\w+/=-])")
_HEX = re.compile(r"[0-9a-f]{16,}$")


# itsdangerous (Flask's sessions and signed values) signs payload.timestamp.signature,
# the timestamp being the epoch second in base64: kept only if it decodes to a plausible date.
_ITSD = re.compile(r"(?<=[\w-]\.)([A-Za-z0-9_-]{6})(?=\.[\w-]{20,})")


def _itsd(m):
    import base64
    try:
        t = int.from_bytes(base64.urlsafe_b64decode(m[1] + "=="), "big")
    except Exception:
        return m[0]
    return "<time>" if 1_400_000_000 < t < 2_500_000_000 else m[0]


def _b64(m):
    b = m[0]
    up, low, dig = (sum(c.isascii() and t(c) for c in b) for t in (str.isupper, str.islower, str.isdigit))
    # base64 of random bytes: about 40% capitals, 40% small letters, 15% digits; a path is mostly small letters
    shaped = up >= .25 * len(b) and low >= .25 * len(b) and dig >= 2
    random = ("+" in b or b.endswith("=") or shaped) and low and up and dig
    return "<token>" if random else b


def _word(m):
    w = m[0]
    low, up, dig = re.search("[a-z]", w), re.search("[A-Z]", w), re.search("[0-9]", w)
    if _HEX.match(w) and dig and low:
        return "<hex>"
    if low and up and dig or (len(w) >= 24 and low and dig and "_" not in w and "-" not in w):
        return "<token>"
    if len(w) >= 40 and low and up and "_" not in w[1:-1]:
        return "<token>"
    # One random word of 32 letters and digits in 270 holds no digit. Half of it is capitals, and of a name such as
    # XMLHttpRequestEventTarget less than a third; short ones, such as HTTPSConnectionPool, have more.
    if len(w) > 20 and low and up and w.isalpha() and .35 <= sum(map(str.isupper, w)) / len(w) <= .65:
        return "<token>"
    return w


class Normal(str):
    """A normalised text, with the times it held: (seconds, how it is written, the text itself), and the values
    masked for looking random. One that two runs with different seeds agree on is not random: see compare.py."""
    times, looks_random = (), ()


_ARGS = re.compile(r"datetime\.(datetime|time)\((\d[\d, ]*)(.*)\)$", re.S)
_ZONE = re.compile(r"key='([^']+)'")
_OFFSET = re.compile(r"timedelta\((?:days=(-?\d+))?(?:, )?(?:seconds=(\d+))?\)")
_TEXT = re.compile(r"(?:(\d{4})-(\d\d)-(\d\d)[T ])?(\d\d):(\d\d)(?::(\d\d)(?:\.(\d+))?)?( ?(?:[+-]\d\d:?\d\d|Z))?$")


_BY_HAND = [re.compile(p) for p in _WRITTEN]
_FORMS = [(re.compile(p), f) for p, f in (
    (_PROTOCOL[0].replace("[ -]", " ").replace(r"|\d\d)", ")"), "%d %b %Y %H:%M:%S %z"), (_PROTOCOL[0], "%d %b %y %H:%M:%S %z"),
    (_PROTOCOL[1], "%b %d %H:%M:%S %Y"), (_PROTOCOL[2], "%d/%b/%Y:%H:%M:%S %z"), (_PROTOCOL[3], "%Y%m%dT%H%M%SZ"),
    (_JOINED, "%Y%m%d%H%M%S"))]


def read_time(raw):
    """(seconds, how it is written) of a time as a text, a repr or an epoch number; None if it is no real time."""
    try:
        m = _ARGS.match(raw)
        if m:
            args = [int(x) for x in m[2].split(",") if x.strip()]
            zone = m[3]
            if m[1] == "time":
                h, mi, s, us = (args + [0] * 4)[:4]
                return h * 3600 + mi * 60 + s + us / 1e6, "time object"
            t = datetime(*args[:7], tzinfo=timezone.utc)
            key, off = _ZONE.search(zone), _OFFSET.search(zone)
            if key:
                from zoneinfo import ZoneInfo
                t = t.replace(tzinfo=ZoneInfo(key[1]))
            elif off:
                t -= timedelta(days=int(off[1] or 0), seconds=int(off[2] or 0))
            return t.timestamp(), "aware object" if zone else "naive object"
        m = _TEXT.match(raw)
        if m:
            clock = int(m[4]) * 3600 + int(m[5]) * 60 + int(m[6] or 0) + float(f"0.{m[7] or 0}")
            style = re.sub(r"\.\d+", ".0", raw[:len(raw) - len(m[8] or "")])
            style = re.sub(r"\d", "0", style) + (m[8] or "")
            if not m[1]:
                return clock, style
            zone = (m[8] or "Z").strip().replace(":", "")
            off = 0 if zone == "Z" else (int(zone[1:3]) * 3600 + int(zone[3:5]) * 60) * (-1 if zone[0] == "-" else 1)
            return datetime(int(m[1]), int(m[2]), int(m[3]), tzinfo=timezone.utc).timestamp() + clock - off, style
        for style, (rx, form) in enumerate(_FORMS):
            if rx.fullmatch(raw):
                t = datetime.strptime(re.sub(r"^[A-Za-z]+,? +", "", raw).replace("GMT", "+0000").replace("UTC", "+0000")
                                      .replace("-", " ", 2 * (style == 1)), form) if style < 5 else \
                    datetime.strptime(re.sub(r"\D", "", raw), form)
                return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp(), ("web", "old web", "asctime", "log", "compact", "joined " + re.sub(r"\d", "", raw))[style]
        for style, rx in enumerate(_BY_HAND):
            if rx.fullmatch(raw):
                h, mi, s = (int(x) for x in re.search(r"(\d\d?):(\d\d):(\d\d)", raw).groups())
                half = re.search(r"([AaPp])\.?[Mm]", raw.rsplit(":", 1)[1])
                h = h % 12 + 12 * (half[1] in "Pp") if half else h
                day = raw[:re.search(r"\d\d?:\d\d:", raw).start()]
                month = re.search(_M, day)
                n = [int(x) for x in re.findall(r"\d+", day)]
                if month:
                    d, y = n
                    mo = _MON.index(month[0]) + 1
                elif style == 1:
                    y, mo, d = n
                else:
                    mo, d, y = n if n[0] <= 12 else (n[1], n[0], n[2])     # or the day first: the same in every run
                t = datetime(y + 2000 * (y < 100), mo, d, h, mi, s, tzinfo=timezone.utc)
                return t.timestamp(), re.sub(r"\d", "0", re.sub(r"[A-Za-z]{3,}", "Mon", raw))
        whole = raw.split(".")[0]
        return float(raw) / (1000 if len(whole) == 13 else 1), f"{len(whole)} digits"
    except (ValueError, OverflowError, KeyError, OSError):
        return None


@lru_cache(maxsize=200_000)
def norm(text):
    if len(text) < 6:
        return text
    times, values = [], []

    def time(sub):
        def one(m):
            t = read_time(m[0])
            if t:
                times.append((*t, m[0]))
            elif _NUMERIC.fullmatch(m[0]):
                return m[0]         # February 30th: a number that only looks like a time
            return sub
        return one

    def value(sub):
        def one(m):
            new = sub(m) if callable(sub) else m.expand(sub)
            if new != m[0]:
                values.append(m[0])
            return new
        return one

    clock = _A_CLOCK.search(text)
    for rx, sub, need in _RULES:
        if need and not (clock if need == "a clock" else need in text if type(need) is str else any(n in text for n in need)):
            continue
        text = rx.sub(time(sub) if sub in ("<time>", "<timestamp>") else value(sub) if sub in _LOOKS_RANDOM else sub, text)
    text = _ITSD.sub(_itsd, text)
    if ".<time>." in text or "eyJ" in text:
        text = _SIGNATURE.sub(value(r"\1<token>"), text)
    text = _WORD.sub(value(_word), _B64.sub(value(_b64), text))
    out = Normal(_SIGNED.sub("<token>:<time>", text) if ":<time>:<token>" in text else text)
    if times:
        out.times = tuple(times)
    if values:
        out.looks_random = tuple(values)
    return out


# Numbers of a run (addresses, savepoints, pytest's folders) are left out: they say nothing even when they repeat.
_LOOKS_RANDOM = (r"\1<blob>\2", "base64,<blob>", "<uuid>", *{s for _, s in _PASSWORDS}, r"\1<tmp>", "tmp<random>")
