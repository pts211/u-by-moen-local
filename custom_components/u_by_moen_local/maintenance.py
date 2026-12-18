"""Firmware delivery over the paired link, for controller firmware 3.4.7 and later.

The controller runs its stock update: it fetches a package made for it,
checks the signature with its own key and writes the other firmware slot.
This module supplies the three things that used to come from a cloud:
the key (read from the controller), the package (packed here) and the
request (one paired write).

Nothing here runs unless `IMAGES` names the image and the owner has put
that file in place.
"""
import hashlib
import ipaddress
import re
import secrets
import struct
import time

from .clock import field
from .controls import SERVICE

MAINT = "E0649CE6-ECCD-4A40-94F4-45DF4E142E07"
KEYS = "E0649CE6-ECCD-4A40-94F4-45DF4E142E08"
INFO = "0000003E-0000-1000-8000-0026BB765291"
SERIAL = "00000030-0000-1000-8000-0026BB765291"
ROUTE = "/api/u_by_moen_local/fw"
EXPIRY = 600  # seconds an offered package waits for its one download

# Plaintext controller images this integration may deliver, by SHA-256:
#   version   what the image reports once it runs
#   runs_on   installed versions it may be sent to
#   file      its name in <config>/u_by_moen_local/
# Add a release only after it has run on a controller.
IMAGES = {
    "6a0f4683c430f03f30abf2fce8be4ab1e220e2ea19edbb6d538a3a35a9226392": {
        "version": "3.4.8", "runs_on": ("3.4.7",), "file": "cfw-3.4.8.plain.bin"},
    "e485824944830b735a7ba1864c7a9485c3cf7869e3e955287719a978310ba969": {
        "version": "3.4.9", "runs_on": ("3.4.8",), "file": "cfw-3.4.9.plain.bin"},
    "cf5faa06dbceb6295fde34269fb964e2286b7574ffd62e07bc1ee402eb65b75c": {
        "version": "3.5.0", "runs_on": ("3.4.9",), "file": "cfw-3.5.0.plain.bin"},
    "0c2c535efbd0c484609fae4687d894076fc4f90205953c961b9205ccffbc7154": {
        "version": "3.5.1", "runs_on": ("3.5.0",), "file": "cfw-3.5.1.plain.bin"},
    "13a347a9c0c722b1cd8e0ea4515d5eca4e22269bd733bd74278a663dc6a737d6": {
        "version": "3.5.2", "runs_on": ("3.5.1",), "file": "cfw-3.5.2.plain.bin"},
    "31340e367642689f5247dbc0f81ead5cf0f5c5b500475aeef5c0b1be93ec88b4": {
        "version": "3.5.3", "runs_on": ("3.5.2",), "file": "cfw-3.5.3.plain.bin"},
    "745bb4ae04735e5b0fa3b09e7463f044a0f55c4bb2c3ac1e7591c1ca9bdb3b09": {
        "version": "3.5.4", "runs_on": ("3.5.3",), "file": "cfw-3.5.4.plain.bin"},
    "63a50853f4ad6c20d47b29f70d36d6f81f73e018d731296cc4d710b09fbafcea": {
        "version": "3.5.5", "runs_on": ("3.5.4",), "file": "cfw-3.5.5.plain.bin"},
    "03cfb43a545c69f0b58c20928a390d805fa5d1b8161acce032990827a78b3970": {
        "version": "3.5.6", "runs_on": ("3.5.5",), "file": "cfw-3.5.6.plain.bin"},
    "48bf4fb3d43af3b9f1b0c6782118beed4f35553cf7c9f0b406658baa7ca8852c": {
        "version": "3.5.7", "runs_on": ("3.5.6",), "file": "cfw-3.5.7.plain.bin"},
}

# Moen's own image, unmodified, to take a controller back to it. It is never offered as an
# update. Only the action `u_by_moen_local.return_to_stock` sends it, to a controller whose serial
# number the owner has typed. After it the controller has no local update, clock or controls:
# the way forward again is the converter app.
STOCK = {
    "c52848d41d4f27e7c3e07cb37ae116505a5443ef1cbaff61c584d9651bd43235": {
        "version": "3.3.0", "runs_on": ("3.5.3",), "file": "cfw-3.3.0.decrypted.bin"},
}


class MaintenanceError(Exception):
    """A refusal with a message that is safe to show."""


def endpoints(pairing):
    """(maintenance, keys) characteristic addresses, or None on firmware without them."""
    maint = field(pairing, SERVICE, MAINT, {"pw"})
    keys = field(pairing, SERVICE, KEYS, {"pr"})
    return (maint, keys) if maint and keys else None


async def signing_key(pairing):
    """Ask for the key window, then read the key once. 64 hex characters or None."""
    found = endpoints(pairing)
    if not found:
        return None
    maint, keys = found
    if await pairing.put_characteristics([(*maint, "K")]):
        return None
    value = (await pairing.get_characteristics([keys])).get(keys, {}).get("value")
    if isinstance(value, str) and re.fullmatch(r"K[0-9a-fA-F]{64}", value):
        return value[1:].lower()
    return None


async def serial_number(pairing):
    target = field(pairing, INFO, SERIAL, {"pr"})
    if not target:
        return None
    value = (await pairing.get_characteristics([target])).get(target, {}).get("value")
    return value if isinstance(value, str) and re.fullmatch(r"[0-9]{6,10}", value) else None


def pack(image, key_hex, nonce=None):
    """The stock container: header, nonce, ChaCha20(signature + image)."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms
    signer = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(key_hex))
    public = signer.public_key().public_bytes_raw()
    nonce = nonce or secrets.token_bytes(8)
    signature = signer.sign(hashlib.sha512(image).digest())
    stream = Cipher(algorithms.ChaCha20(public, struct.pack("<Q", 0) + nonce), mode=None).encryptor()
    return struct.pack("<III", 2, 12, len(image)) + nonce + stream.update(signature + image)


def base_url(host, port):
    """Where the controller fetches from. It accepts a literal private IPv4 address only."""
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError:
        raise MaintenanceError("Home Assistant needs a private IPv4 address the shower can reach.") from None
    private = any(address in ipaddress.ip_network(block)
                  for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
    if not private or not 0 < int(port) < 65536:
        raise MaintenanceError("Home Assistant needs a private IPv4 address the shower can reach.")
    url = f"http://{address}:{int(port)}{ROUTE}"
    if len(url) > 95:
        raise MaintenanceError("The address is too long for the controller.")
    return url


def request(version, installed, url):
    """The paired write that starts an update."""
    if not re.fullmatch(r"[0-9]\.[0-9]\.[0-9]", version) or version == installed:
        raise MaintenanceError("That version cannot be requested.")
    return f"U{version}{url}"


class Offer:
    """One package for one controller, handed out once."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.clear()

    def clear(self):
        self.path = self.package = None
        self.deadline = 0

    def make(self, serial, version, package):
        self.path = f"{ROUTE}/v3/firmware_versions/cfw/{version}/{serial}.bin"
        self.package = package
        self.deadline = self.clock() + EXPIRY

    def take(self, path, remote):
        """The package for this exact path, once, to a device on a private network."""
        try:
            local = ipaddress.ip_address(remote).is_private
        except ValueError:
            local = False
        if not local or self.package is None or path != self.path or self.clock() > self.deadline:
            return None
        package = self.package
        self.clear()
        return package


def choose(installed, read, images=None):
    """(sha256, entry, image) of an allowed image for this installed version whose file is present."""
    for digest, entry in (IMAGES if images is None else images).items():
        if installed in entry["runs_on"]:
            image = read(digest, entry)
            if image is not None and hashlib.sha256(image).hexdigest() == digest:
                return digest, entry, image
    return None


async def start(pairing, offer, image, version, installed, host, port):
    """Read the key, pack, put the package on offer and ask the controller to fetch it."""
    found = endpoints(pairing)
    if not found:
        raise MaintenanceError("This controller's firmware has no local update.")
    serial = await serial_number(pairing)
    if not serial:
        raise MaintenanceError("The controller's serial number could not be read.")
    url = base_url(host, port)
    wanted = request(version, installed, url)
    key = await signing_key(pairing)
    if not key:
        raise MaintenanceError("The controller did not give its firmware key.")
    offer.make(serial, version, pack(image, key))
    if await pairing.put_characteristics([(*found[0], wanted)]):
        offer.clear()
        raise MaintenanceError("The controller refused the update request.")


async def return_to_stock(pairing, offer, installed, read, typed_serial, host, port):
    """Send Moen's own image to the controller whose serial number was typed. Returns its version."""
    if not endpoints(pairing):
        raise MaintenanceError("This controller's firmware has no local update.")
    found = choose(installed, read, STOCK)
    if not found:
        raise MaintenanceError(f"There is no Moen image for firmware {installed} in the u_by_moen_local folder, "
                               "or the file there is not the expected one.")
    serial = await serial_number(pairing)
    if not serial or str(typed_serial).strip() != serial:
        raise MaintenanceError("The serial number does not match this controller.")
    _, entry, image = found
    await start(pairing, offer, image, entry["version"], installed, host, port)
    return entry["version"]

