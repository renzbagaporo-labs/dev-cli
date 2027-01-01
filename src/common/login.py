"""The password the pages ask for, without which they are closed unless dev web password --off opened them to everyone: its hash, what a browser that gave it holds, and the devices
that need not give it."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import unicodedata

from common.runtime import CONFIG, Fail, held

PASSWORD = CONFIG / "password"
OFF = "off"  # What the file has in place of a hash after dev web password --off.
CLOSED = "the pages are closed until dev web password, run in a terminal on this machine, sets a password; dev web password --off opens them without one"
# The approved devices, {of: what only their password makes, devices: [{id, user, name, key, since}]}.
DEVICES = CONFIG / "devices"
ROUNDS = 600_000
YEAR = 365 * 86400


def derived(password, salt, rounds):
    return hashlib.pbkdf2_hmac("sha256", unicodedata.normalize("NFC", password).encode(), salt, rounds)


class Closed(Fail):
    """No password is set, and nobody said to go without one."""
    def __init__(self):
        super().__init__(CLOSED)


def stored():
    """(rounds, salt, key) of the password set, None when dev web password --off had the pages open without one. Without the file
    they are Closed, and one that cannot be read is an error too: neither is taken for no password."""
    try:
        text = PASSWORD.read_text().strip()
        if text == OFF:
            return None
        kind, rounds, salt, key = text.split("$")
        if kind != "pbkdf2_sha256" or not key:
            raise ValueError
        return int(rounds), base64.b64decode(salt, validate=True), base64.b64decode(key, validate=True)
    except FileNotFoundError:
        raise Closed()
    except (OSError, ValueError):
        raise Fail(f"{PASSWORD} cannot be read; dev web password sets the password again")


def matches(password, found):
    rounds, salt, key = found
    return hmac.compare_digest(derived(password, salt, rounds), key)


def write(path, text):
    """Write the file, yours alone, in one step."""
    CONFIG.mkdir(parents=True, exist_ok=True)
    new = path.with_name(f".{path.name}.{os.getpid()}")
    new.unlink(missing_ok=True)
    with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(text + "\n")
    os.replace(new, path)


def set_password(password):
    """Store password's hash; whether that changed it. The same one again keeps every browser signed in and every device
    approved."""
    with held("login"):
        try:
            found = stored()
        except Fail:
            found = None
        if found and matches(password, found):
            return False
        salt = secrets.token_bytes(16)
        write(PASSWORD, "$".join(["pbkdf2_sha256", str(ROUNDS), *(base64.b64encode(part).decode()
                                                                 for part in (salt, derived(password, salt, ROUNDS)))]))
        DEVICES.unlink(missing_ok=True)  # Which another password makes worthless anyway.
        return True


def closed():
    """Whether the pages are closed, as no password is set."""
    try:
        stored()
    except Closed:
        return True
    except Fail:
        pass
    return False


def go_without():
    """Have the pages open without a password, until another is set."""
    with held("login"):
        DEVICES.unlink(missing_ok=True)
        write(PASSWORD, OFF)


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
    """What dev web share --curl's command shows, which lets it send files and nothing else."""
    return proof(found, "upload")


def listed(found):
    """{id: device} of the devices approved while found, by stored(), was the password; Fail when the file cannot be read."""
    try:
        said = json.loads(DEVICES.read_text())
        if not found or not hmac.compare_digest(said["of"].encode(), proof(found, "devices").encode()):
            return {}
        for one in said["devices"]:
            if not all(one[of] and isinstance(one[of], str) for of in ("id", "name", "key", "since")) or type(one["user"]) is not int:
                raise ValueError
        return {one["id"]: one for one in said["devices"]}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Fail(f"{DEVICES} cannot be read, so no device is approved; signing in with the tick writes it again")


def approved(found):
    """listed, none when the file cannot be read."""
    try:
        return listed(found)
    except Fail:
        return {}


def keep(found, devices):
    write(DEVICES, json.dumps({"of": proof(found, "devices"), "devices": list(devices.values())}))


def approve(found, device):
    """Add device, {id, user, name}, whose browser has just given the password found. The device as it is kept, with a key of
    its own, by which one that is forgotten and approved again has nothing of before; None when that is no longer the
    password, or nothing can be written."""
    try:
        with held("login"):
            if stored() != found:
                return None
            devices = approved(found)
            before = devices.get(device["id"], {})
            key = before["key"] if before.get("user") == device["user"] else secrets.token_hex(16)
            devices[device["id"]] = {**device, "key": key, "since": before.get("since") or time.strftime("%Y-%m-%d %H:%M")}
            keep(found, devices)
            return devices[device["id"]]
    except (Fail, OSError):
        return None


def forget(wanted):
    """Remove the approved device with this name or id, which it returns."""
    with held("login"):
        devices = listed(found := stored())
        fits = [one for one in devices.values() if wanted == one["id"]] or \
            [one for one in devices.values() if wanted.casefold() == one["name"].casefold()]
        if len(fits) != 1:
            ids = ", ".join(one["id"] for one in fits)
            raise Fail(f"several approved devices are called {wanted}: give the id of one, {ids}" if fits else
                       f"no approved device is called {wanted}; dev web devices lists them")
        del devices[fits[0]["id"]]
        keep(found, devices)
        return fits[0]


def device_ticket(found, device, address):
    """What a browser on an approved device shows from then on, for a year, from this address."""
    until = str(int(time.time()) + YEAR)
    return f"{until}.{device['id']}.{proof(found, device_text(device, until, address))}"


def device_text(device, until, address):
    return f"device {until} {device['id']} {device['key']} {address}"


def valid_device(found, given, address):
    """The approved device whose device_ticket given is, shown from the address it was made for; else None."""
    until, _, rest = given.partition(".")
    name, _, mac = rest.partition(".")
    device = approved(found).get(name)
    if device and until.isascii() and until.isdecimal() and len(until) < 12 and int(until) > time.time() \
            and hmac.compare_digest(mac.encode(), proof(found, device_text(device, until, address)).encode()):
        return device
    return None
