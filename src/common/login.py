"""The password the pages ask for, when dev login set one: its hash, and what a browser that gave it holds."""

import base64
import hashlib
import hmac
import os
import secrets
import time
import unicodedata

from common.runtime import CONFIG, Fail

PASSWORD = CONFIG / "password"
ROUNDS = 600_000
YEAR = 365 * 86400


def derived(password, salt, rounds):
    return hashlib.pbkdf2_hmac("sha256", unicodedata.normalize("NFC", password).encode(), salt, rounds)


def stored():
    """(rounds, salt, key) of the password set, None when there is none. A file that cannot be read is an error,
    never no password."""
    try:
        kind, rounds, salt, key = PASSWORD.read_text().strip().split("$")
        if kind != "pbkdf2_sha256" or not key:
            raise ValueError
        return int(rounds), base64.b64decode(salt, validate=True), base64.b64decode(key, validate=True)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise Fail(f"{PASSWORD} cannot be read; dev login sets the password again")


def matches(password, found):
    rounds, salt, key = found
    return hmac.compare_digest(derived(password, salt, rounds), key)


def set_password(password):
    """Store password's hash; whether that changed it. The same one again keeps every browser signed in."""
    try:
        found = stored()
    except Fail:
        found = None
    if found and matches(password, found):
        return False
    salt = secrets.token_bytes(16)
    line = "$".join(["pbkdf2_sha256", str(ROUNDS), *(base64.b64encode(part).decode()
                                                    for part in (salt, derived(password, salt, ROUNDS)))])
    CONFIG.mkdir(parents=True, exist_ok=True)
    new = PASSWORD.with_name(f".password.{os.getpid()}")
    new.unlink(missing_ok=True)
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(line + "\n")
    os.replace(new, PASSWORD)
    return True


def proof(found, what):
    """What only somebody with the password's hash can make for what: another password makes another."""
    return hmac.new(found[2], what.encode(), hashlib.sha256).hexdigest()


def ticket(found):
    """What a browser that gave the password shows from then on, for a year."""
    until = str(int(time.time()) + YEAR)
    return f"{until}.{proof(found, f'browser {until}')}"


def valid(found, given):
    until, _, mac = given.partition(".")
    return (until.isascii() and until.isdecimal() and len(until) < 12 and int(until) > time.time()
            and hmac.compare_digest(mac.encode(), proof(found, f"browser {until}").encode()))


def upload_key(found):
    """What dev share --curl's command shows, which lets it send files and nothing else."""
    return proof(found, "upload")
