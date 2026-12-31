"""Access to the browser version from another device (a phone on the home Wi-Fi).

- ``money-man-web`` listens on this computer only; ``money-man-web --phone`` also on the
  network, and only once a passcode is set.
- This computer is never asked. Another device must enter the passcode, once per browser
  session, or once for good when "Remember this device" is ticked: its browser then keeps a
  long random key, of which only a hash is stored here. A device can be forgotten.
- The passcode is stored as a salted scrypt hash, never in plain text. Wrong tries lock the
  device's address for a while.

The connection is plain HTTP: the passcode and the figures cross the Wi-Fi unencrypted. Fit
for a home network with its own Wi-Fi password, not for a public one (docs/privacy.md).
"""

import hashlib
import hmac
import ipaddress
import json
import secrets
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime

from .data.repository import Repository

PASSCODE_KEY = "web.passcode"  # "scrypt$n$r$p$salt hex$hash hex"
DEVICES_KEY = "web.devices"  # JSON: the remembered devices
DEVICE_PREFERENCE = "money_man.device"  # in the device's browser: "<device id>.<key>"
MIN_LENGTH = 6
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 1
MAX_FAILURES = 5  # then the address is locked for LOCK_SECONDS
LOCK_SECONDS = 300


class AccessError(ValueError):
    """A passcode refused (too short, not confirmed)."""


def is_local(client_ip: str | None) -> bool:
    """This computer: the desktop app (no address) or a browser on it (loopback)."""
    if not client_ip:
        return True
    try:
        address = ipaddress.ip_address(client_ip)
    except ValueError:
        return client_ip == "localhost"
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_loopback


# --- Passcode -------------------------------------------------------------------------------


def _scrypt(passcode: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(passcode.encode(), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024)


def hash_passcode(passcode: str) -> str:
    salt = secrets.token_bytes(16)
    digest = _scrypt(passcode, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def check_passcode(stored: str | None, attempt: str) -> bool:
    if not stored or not attempt:
        return False
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        found = _scrypt(attempt, bytes.fromhex(salt), int(n), int(r), int(p))
    except ValueError:
        return False
    return hmac.compare_digest(found, bytes.fromhex(digest))


def passcode_set(repository: Repository) -> bool:
    return bool(repository.get_setting(PASSCODE_KEY))


def set_passcode(repository: Repository, passcode: str, again: str) -> None:
    """Set or change the passcode; the remembered devices are forgotten (they must enter the
    new one)."""
    if len(passcode) < MIN_LENGTH:
        raise AccessError(f"The passcode needs at least {MIN_LENGTH} characters.")
    if passcode != again:
        raise AccessError("The two passcodes differ.")
    repository.set_setting(PASSCODE_KEY, hash_passcode(passcode))
    repository.set_setting(DEVICES_KEY, None)


def remove_passcode(repository: Repository) -> None:
    """No passcode: other devices cannot get in (and --phone does not start)."""
    repository.set_setting(PASSCODE_KEY, None)
    repository.set_setting(DEVICES_KEY, None)


# --- Remembered devices ---------------------------------------------------------------------


@dataclass(frozen=True)
class Device:
    id: str
    name: str  # from the browser's user agent, to recognise it
    key_hash: str  # sha-256 of the key kept in the device's browser
    added: str  # ISO date and time
    last_seen: str


def devices(repository: Repository) -> list[Device]:
    stored = repository.get_setting(DEVICES_KEY)
    return [Device(**d) for d in json.loads(stored)] if stored else []


def _save(repository: Repository, found: list[Device]) -> None:
    repository.set_setting(DEVICES_KEY, json.dumps([asdict(d) for d in found]) if found else None)


def _hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()  # the key is random: no salt needed


def _now() -> str:
    return datetime.now().isoformat(timespec="minutes")


def device_name(user_agent: str | None) -> str:
    agent = user_agent or ""
    system = next(
        (n for n in ("iPhone", "iPad", "Android", "Windows", "Mac OS", "Linux") if n in agent),
        "Unknown device",
    )
    browser = next(
        (
            n
            for n, mark in (
                ("Edge", "Edg/"),
                ("Firefox", "Firefox/"),
                ("Chrome", "Chrome/"),
                ("Chrome", "CriOS/"),
                ("Safari", "Safari/"),
            )
            if mark in agent
        ),
        "browser",
    )
    return f"{system}, {browser}"


def remember_device(repository: Repository, user_agent: str | None) -> str:
    """A new remembered device; returns what its browser keeps ("<id>.<key>")."""
    device_id, key = secrets.token_hex(4), secrets.token_urlsafe(32)
    now = _now()
    found = devices(repository)
    found.append(Device(device_id, device_name(user_agent), _hash_key(key), now, now))
    _save(repository, found)
    return f"{device_id}.{key}"


def recognise_device(repository: Repository, kept: str | None) -> bool:
    """Whether ``kept`` (from the device's browser) is a remembered device's; notes the
    visit."""
    if not kept or "." not in kept or not passcode_set(repository):
        return False
    device_id, key = kept.split(".", 1)
    found = devices(repository)
    for i, d in enumerate(found):
        if d.id == device_id and hmac.compare_digest(d.key_hash, _hash_key(key)):
            found[i] = Device(d.id, d.name, d.key_hash, d.added, _now())
            _save(repository, found)
            return True
    return False


def forget_device(repository: Repository, device_id: str) -> None:
    _save(repository, [d for d in devices(repository) if d.id != device_id])


# --- Wrong tries ----------------------------------------------------------------------------


class Attempts:
    """Wrong passcodes per address: after MAX_FAILURES, locked for LOCK_SECONDS."""

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._failures: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def locked_for(self, address: str) -> int:
        """Seconds left before ``address`` may try again; 0 when it may."""
        with self._lock:
            count, since = self._failures.get(address, (0, 0.0))
            if count < MAX_FAILURES:
                return 0
            left = LOCK_SECONDS - (self._clock() - since)
            if left <= 0:
                del self._failures[address]
                return 0
            return int(left) + 1

    def failed(self, address: str) -> None:
        with self._lock:
            count, _ = self._failures.get(address, (0, 0.0))
            self._failures[address] = (count + 1, self._clock())

    def succeeded(self, address: str) -> None:
        with self._lock:
            self._failures.pop(address, None)


ATTEMPTS = Attempts()  # shared by every browser session of the running app
