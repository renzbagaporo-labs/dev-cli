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
    return not match or not said.startswith("0001-") and \
        calendar.timegm(time.strptime(match[1], "%Y-%m-%dT%H:%M:%S")) <= time.time()


def device_of(whois, status, peer, local):
    """{id, user, name} of the device with the address peer, by tailscale whois --json and status --json, for a connection
    to local. None unless local is this PC's in Tailscale, and for this PC itself, a device that stands for others, a tagged
    one, which is nobody's, one shared in from another network, and one whose key has expired. What the two do not say as
    expected raises one of DOUBTS."""
    me, node = status["Self"], whois["Node"]
    own, allowed = ({ipaddress.ip_network(one) for one in node[of]} for of in ("Addresses", "AllowedIPs"))
    mine = {ipaddress.ip_network(one) for one in me["TailscaleIPs"]}
    if status["BackendState"] != "Running" or ipaddress.ip_network(local) not in mine or ipaddress.ip_network(peer) not in own:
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
        return None
    name = clean(node.get("ComputedName") or node["Name"].partition(".")[0])[:NAME_MAX]
    return {"id": node["StableID"], "user": node["User"], "name": name or node["StableID"]}


DOUBTS = OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError, RecursionError


class Tailnet:
    """Asks Tailscale, for one visit at a time and for an address at most every KEPT seconds, whatever visitors do."""
    PATIENCE = 1.5  # Seconds an answer may take, and those before it.
    KEPT = 10

    def __init__(self):
        self.lock, self.known = threading.Lock(), {}

    def device(self, peer, port, local):
        """device_of the peer's address and port, connected to this PC's address local; None in any doubt."""
        if not self.fresh(peer, local):
            if not self.lock.acquire(timeout=self.PATIENCE):
                return None
            try:
                if not self.fresh(peer, local):
                    if len(self.known) > 100:
                        self.known = {}
                    self.known[peer, local] = time.monotonic(), self.ask(peer, port, local)
            finally:
                self.lock.release()
        return self.known.get((peer, local), (0, None))[1]

    def fresh(self, peer, local):
        known = self.known.get((peer, local))
        return known and time.monotonic() - known[0] < self.KEPT

    def ask(self, peer, port, local):
        until = time.monotonic() + self.PATIENCE

        def said(*args):
            answer = subprocess.run([tailscale, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, timeout=until - time.monotonic(), check=True)
            return json.loads(answer.stdout)

        if not (tailscale := shutil.which("tailscale")):
            return None
        try:
            whois = said("whois", "--json", f"[{peer}]:{port}" if peer.version == 6 else f"{peer}:{port}")
            return device_of(whois, said("status", "--json", "--peers=false"), peer, local)
        except DOUBTS:
            return None
