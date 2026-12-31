"""Takes identity tokens, cookies, e-mail addresses and signed-link secrets out of a recording.

The recorder runs every request through this before it writes anything, so no raw token is ever on
disk. `test_fixtures.py` checks the result with its own patterns, not with these.
"""
import re

PLACEHOLDER_EMAIL = "<email>"
PLACEHOLDER_TOKEN = "<token>"
REMOVED = "<removed>"

# Compared after lower-casing and dropping "-" and "_".
SECRET_KEYS = frozenset({
    "authorization", "proxyauthorization", "cookie", "setcookie", "xworkspaceidentity", "identity",
    "token", "accesstoken", "refreshtoken", "idtoken", "apikey", "apikeys", "password", "secret",
    "clientsecret", "xapikey",
})
EMAIL_KEYS = frozenset({"xworkspaceuser"})

_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}")
_BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_SIGNED = re.compile(r"(?i)([?&](?:x-amz-signature|x-amz-credential|x-amz-security-token|signature|sig|token|key)=)[^&\"'\s\\<>]+")


def scrub_text(text: str) -> str:
    text = _JWT.sub(PLACEHOLDER_TOKEN, text)
    text = _BEARER.sub(rf"\1 {PLACEHOLDER_TOKEN}", text)
    text = _SIGNED.sub(rf"\1{REMOVED}", text)
    return _EMAIL.sub(PLACEHOLDER_EMAIL, text)


def scrub(value):
    """A copy of a JSON value with every secret replaced."""
    if isinstance(value, dict):
        return {key: _scrub_entry(key, item) for key, item in value.items()}
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if isinstance(value, str):
        return scrub_text(value)
    return value


def _scrub_entry(key, item):
    name = str(key).lower().replace("-", "").replace("_", "")
    if name in SECRET_KEYS and item not in (None, "", {}, []):
        return PLACEHOLDER_TOKEN if "identity" in name else REMOVED
    if name in EMAIL_KEYS and item:
        return PLACEHOLDER_EMAIL
    return scrub(item)
