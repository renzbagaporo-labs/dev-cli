"""dev login: the password the pages in the browser ask for."""

import getpass
import sys

from common.login import PASSWORD, set_password
from common.runtime import Fail
from common.sharing import base_url


def cmd_login(off):
    if off:
        found = PASSWORD.exists()
        PASSWORD.unlink(missing_ok=True)
        return print("dev: password removed; the pages open without one" if found else "dev: there is no password")
    if sys.stdin.isatty():
        password = getpass.getpass("New password for dev's pages: ")
        if password != getpass.getpass("Again: "):
            raise Fail("the two differ; the password is as it was")
    else:
        password = sys.stdin.read().rstrip("\r\n")
    if len(password) < 8:
        raise Fail("a password has at least 8 characters")
    if set_password(password):
        print(f"dev: password set; every browser signs in with it, at {base_url()}/")
    else:
        print("dev: that is the password already")
