"""dev login: the password the pages in the browser ask for, and the devices that need not give it."""

import getpass
import sys

from common.login import forget, listed, remove_password, set_password, stored
from common.runtime import Fail
from common.sharing import base_url


def cmd_login(off, devices, forgotten):
    if off:
        return print("dev: password removed; the pages open without one" if remove_password() else "dev: there is no password")
    if devices:
        found = sorted(listed(stored()).values(), key=lambda one: (one["name"].casefold(), one["id"]))
        width = max((len(one["name"]) for one in found), default=0)
        return print("\n".join(f"{one['name']:<{width}}  since {one['since']}  {one['id']}" for one in found) or
                     "dev: no device is approved")
    if forgotten is not None:
        name = forget(forgotten)["name"]
        return print(f"dev: {name} is forgotten, and its terminals end. A browser on it that signed in without the tick stays "
                     "signed in; another password signs out every one")
    if sys.stdin.isatty():
        password = getpass.getpass("New password for dev's pages: ")
        if password != getpass.getpass("Again: "):
            raise Fail("the two differ; the password is as it was")
    else:
        password = sys.stdin.read().rstrip("\r\n")
    if len(password) < 8:
        raise Fail("a password has at least 8 characters")
    if set_password(password):
        print(f"dev: password set; every browser signs in with it, on every device, at {base_url()}/")
    else:
        print("dev: that is the password already")
