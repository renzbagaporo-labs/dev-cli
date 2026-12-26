"""Which device of your Tailscale network a visit comes from, as Tailscale on this PC has it. In any doubt, none."""

import calendar
import ipaddress
import json
import re
import shutil
import socket
import subprocess
import threading
import time

from common.names import clean

RANGES = ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48")
NAME_MAX = 40


def tailnet_address(text):
    """text as an address where it is one of Tailscale's, also one of IPv4 written as IPv6; else None."""
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return None
    address = getattr(address, "ipv4_mapped", None) or address
    return address if any(address in range_ for range_ in RANGES) else None


def of_this_pc(address):
    """Whether the address is one of this PC's: only those can be bound to."""
    with socket.socket(socket.AF_INET6 if address.version == 6 else socket.AF_INET) as probe:
        try:
            probe.bind((str(address), 0))
            return True
        except OSError:
            return False


def expired(said):
    """Whether the time a key ends, as Tailscale writes it, is past; the year 1 is for one that does not end."""
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z", said)
    if not match:
        raise ValueError(said)
    return not said.startswith("0001-") and \
        calendar.timegm(time.strptime(match[1], "%Y-%m-%dT%H:%M:%S")) <= time.time()


def device_of(whois, status, peer, local):
    """{id, user, name} of the device with the address peer, by tailscale whois --json and status --json, for a connection
    to local. None unless local is this PC's in Tailscale, and for this PC itself, a device that stands for others, a tagged
    one, which is nobody's, one shared in from another network, and one whose key has expired. What the two do not say as
    expected, as while Tailscale is off, raises one of DOUBTS."""
    me, node = status["Self"], whois["Node"]
    own, allowed = ({ipaddress.ip_network(one) for one in node[of]} for of in ("Addresses", "AllowedIPs"))
    mine = {ipaddress.ip_network(one) for one in me["TailscaleIPs"]}
    if status["BackendState"] != "Running":
        raise ValueError(status["BackendState"])
    if ipaddress.ip_network(local) not in mine or ipaddress.ip_network(peer) not in own:
        return None
    if node["StableID"] == me["ID"] or own & mine or of_this_pc(peer):
        return None
    if not allowed or allowed - own or any(one.num_addresses > 1 for one in own):  # A subnet router or an exit node.
        return None
    if node.get("Tags") or whois["UserProfile"]["LoginName"] in ("", "tagged-devices"):
        return None
    if node.get("Sharer") or node["Hostinfo"].get("ShareeNode"):
        return None
    if node.get("Expired") or expired(node.get("KeyExpiry", "0001-01-01T00:00:00Z")):
        return None
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", node["StableID"]) or type(node["User"]) is not int:
        raise ValueError(node["StableID"])
    name = clean(node.get("ComputedName") or node["Name"].partition(".")[0])[:NAME_MAX]
    return {"id": node["StableID"], "user": node["User"], "name": name or node["StableID"]}


DOUBTS = OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError, RecursionError


class Seen:
    """What Tailscale said of an address: last (said, at when), and last clearly (clear, at told), each a device, False for
    none that may be approved, or None; when it is to be asked again, whether a thread does, whether it was once the clear answer
    was too old, and when it was last used for an
    approved device."""
    said, clear, asking, over = None, None, False, False
    when = told = due = used = float("-inf")


class Tailnet:
    """Asks Tailscale, for one visit at a time and for an address at most every KEPT seconds, whatever visitors do."""
    PATIENCE = 1.5  # Seconds an answer may take, and those before it.
    KEPT = 10
    AGAIN = 60  # Seconds between two looks at who has the address of a device that is let in.

    LASTS = 900  # Seconds a clear yes counts for while no other clear answer comes.
    ROOM = 100  # Addresses it remembers besides those it must.

    def __init__(self):
        self.asking, self.changing = threading.Lock(), threading.Lock()
        self.seen = {}  # {(peer, local): Seen}, looked at and changed as a whole while changing is held.

    def device(self, peer, port, local):
        """device_of the peer's address and port, connected to this PC's address local; None in any doubt."""
        if not self.fresh(peer, local):
            if not self.asking.acquire(timeout=self.PATIENCE):
                return None
            try:
                if not self.fresh(peer, local):
                    self.note(peer, local, self.ask(peer, port, local))
            finally:
                self.asking.release()
        with self.changing:
            return (peer, local) in self.seen and self.seen[peer, local].said or None

    def note(self, peer, local, said):
        with self.changing:
            now = time.monotonic()
            if (peer, local) not in self.seen and len(self.seen) >= self.ROOM:
                # Not a clear no, nor what an approved device or its terminal goes by.
                self.seen = {at: one for at, one in self.seen.items() if one.clear is False or now - one.used < 2 * self.AGAIN}
            one = self.seen.setdefault((peer, local), Seen())
            one.said, one.when, one.due = said, now, now + self.AGAIN
            if said is not None:
                one.clear, one.told, one.over = said, now, False

    def still(self, device, visit):
        """Whether device, approved before, still has the address of visit and may be approved, as far as Tailscale last told
        clearly, within LASTS seconds. It is asked again after AGAIN seconds: meanwhile, for one seen of late, the last clear
        answer counts; else this waits."""
        peer, _, local = visit
        with self.changing:
            now, one = time.monotonic(), self.seen.get((peer, local))
            none = one and one.clear is not False and now - one.told > self.LASTS  # No answer that counts.
            if none and one.clear and not one.over:
                one.over, one.when = True, float("-inf")  # At its end it is asked once more, however short ago it did not tell.
            wait = not one or now > one.due + self.AGAIN or none and now > one.when + self.KEPT
            again = not wait and now > one.due and not one.asking
            if again:
                one.asking = True
        if wait:
            self.device(*visit)
        elif again:
            threading.Thread(target=self.again, args=(one, visit), daemon=True).start()
        with self.changing:
            if not (one := self.seen.get((peer, local))):
                return False
            one.used = time.monotonic()
            return bool(one.clear) and one.used - one.told <= self.LASTS and (one.clear["id"], one.clear["user"]) == (device["id"], device["user"])

    def again(self, one, visit):
        """Ask about visit, of which one is what was seen. Only an answer, by note, puts off the next time."""
        try:
            self.device(*visit)
        finally:
            with self.changing:
                one.asking = False

    def fresh(self, peer, local):
        with self.changing:
            one = self.seen.get((peer, local))
            return one and time.monotonic() - one.when < self.KEPT

    def ask(self, peer, port, local):
        """The device, False when Tailscale tells that it is none to approve or knows none there, None when it does not tell."""
        until = time.monotonic() + self.PATIENCE

        def said(*args):
            answer = subprocess.run([tailscale, *args], stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=until - time.monotonic())
            if args[0] == "whois" and answer.returncode and re.search(rb"peer not found|no match for", answer.stderr, re.I):
                return None
            answer.check_returncode()
            return json.loads(answer.stdout)

        if not (tailscale := shutil.which("tailscale")):
            return None
        try:
            whois = said("whois", "--json", f"[{peer}]:{port}" if peer.version == 6 else f"{peer}:{port}")
            status = said("status", "--json", "--peers=false")
            if whois is None:
                return False if status["BackendState"] == "Running" else None
            return device_of(whois, status, peer, local) or False
        except DOUBTS:
            return None
