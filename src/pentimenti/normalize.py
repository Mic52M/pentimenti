"""Masks for values that are random by construction. Everything else is learned from two runs."""
import re
from functools import lru_cache

_DT = r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?: ?[+-]\d\d:?\d\d|Z)?"
_RULES = [(re.compile(p), s) for p, s in [
    (r"base64,[A-Za-z0-9+/=]+", "base64,<blob>"),
    (r"(Message-ID[^<\n]{0,8}<)[^>]+", r"\1msgid"),
    (r"0x[0-9a-f]{6,}", "<addr>"),
    (r"\bs\d+_x\d+\b", "<savepoint>"),
    (r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "<uuid>"),
    (r"datetime\.(?:datetime|time)\([^()]*(?:\([^()]*\)[^()]*)*\)", "<time>"),
    (_DT, "<time>"),
    (r"\b\d\d:\d\d:\d\d\.\d{3,9}\b", "<time>"),     # a time of day to the microsecond comes from a clock
    (r"\b1[6-9]\d{8}(?:\d{3})?(?:\.\d+)?\b", "<timestamp>"),     # epoch seconds or milliseconds
    (r'(?:argon2|pbkdf2_sha256|bcrypt|scrypt)\$[^\s"\',\\]+|\$2[aby]\$\d\d\$[./A-Za-z0-9]{53}', "<hash>"),
    (r":1[a-zA-Z0-9]{5}:(?=[\w-]{16,})", ":<time>:"),
    (r"(:<time>:)[\w-]{20,}", r"\1<token>"),
    (r'(File "[^"]+", line )\d+', r"\1<n>"),
    (r"(/tmp/|/var/folders/)[^\s'\",)]+", r"\1<tmp>"),
    (r"\btmp[a-z0-9_]{8}\b", "tmp<random>"),          # names made by tempfile, anywhere
]]
_SIGNED = re.compile(r"\.?(?:<token>|e30|[\w-]+):<time>(?=:<token>)")
_WORD = re.compile(r"[\w-]{16,}")
# Base64 of random bytes, such as a secret sealed with libsodium, whose randomness the recorder cannot pin.
# Masked whole: its + and / fall at random, so the word rule below would cut it into a random number of parts.
_B64 = re.compile(r"(?<![\w+/=])[A-Za-z0-9+/]{32,}={0,2}(?![\w+/=])")
_HEX = re.compile(r"[0-9a-f]{16,}$")


def _b64(m):
    b = m[0]
    random = ("+" in b or b.endswith("=")) and re.search("[a-z]", b) and re.search("[A-Z]", b) and re.search("[0-9]", b)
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
    return w


@lru_cache(maxsize=200_000)
def norm(text):
    if len(text) < 6:
        return text
    for rx, sub in _RULES:
        text = rx.sub(sub, text)
    return _SIGNED.sub("<token>:<time>", _WORD.sub(_word, _B64.sub(_b64, text)))
