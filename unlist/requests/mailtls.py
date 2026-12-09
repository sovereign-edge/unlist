"""TLS for the opt-out mailbox.

An ordinary provider is checked the ordinary way: the system's trusted roots and the host
name. Proton Mail has no IMAP or SMTP of its own; it is reached through Proton Mail
Bridge, which presents a self-signed certificate made for 127.0.0.1. For Bridge the
certificate's SHA-256 fingerprint is pinned instead, and the password is sent only after
the fingerprint has matched. With no fingerprint saved yet nothing is sent at all: the
error carries the fingerprint seen, and the Settings check offers to pin it.
"""

from __future__ import annotations

import hashlib
import os
import ssl

BRIDGE = "proton-bridge"
PROVIDERS = ("", BRIDGE)

# Proton Mail Bridge's defaults. On the home server they are reached over Tailscale.
BRIDGE_IMAP_PORT = 1143
BRIDGE_SMTP_PORT = 1025


class PinError(ssl.SSLError):
    """Bridge's certificate is not the pinned one, or none is pinned yet."""

    def __init__(self, message: str, seen: str = "") -> None:
        super().__init__(message)
        self.seen = seen

    def __str__(self) -> str:  # SSLError formats its args as a tuple otherwise
        return self.args[0]


def provider() -> str:
    return (os.environ.get("UNLIST_MAIL_PROVIDER") or "").strip().lower()


def is_bridge() -> bool:
    return provider() == BRIDGE


def normalise_fingerprint(value: str) -> str:
    return value.replace(":", "").replace(" ", "").strip().lower()


def pinned_fingerprint() -> str:
    return normalise_fingerprint(os.environ.get("UNLIST_BRIDGE_CERT_SHA256") or "")


def context() -> ssl.SSLContext:
    """The TLS context for either server: verified normally, or open to exactly the
    certificate check_pin accepts (chain and name are meaningless for a self-signed
    127.0.0.1 certificate reached over Tailscale; the pin is the identity)."""
    if not is_bridge():
        return ssl.create_default_context()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def fingerprint(sock) -> str:
    der = sock.getpeercert(binary_form=True) if sock is not None else None
    if not der:
        raise PinError("the server presented no certificate")
    return hashlib.sha256(der).hexdigest()


def check_pin(sock) -> str:
    """For Bridge, refuse unless the peer's certificate is the pinned one. Call it after the
    TLS handshake and before the password goes out. Returns the fingerprint seen."""
    if not is_bridge():
        return ""
    seen = fingerprint(sock)
    expected = pinned_fingerprint()
    if not expected:
        raise PinError(
            "no Bridge certificate is pinned yet; run the mailbox check on the Settings page "
            f"to pin the one this server shows (SHA-256 {seen})",
            seen,
        )
    if seen != expected:
        raise PinError(
            "Bridge's certificate is not the pinned one; nothing was sent. If Bridge was "
            f"reinstalled, pin the new one on the Settings page (seen SHA-256 {seen})",
            seen,
        )
    return seen


def imap_starttls(port: int) -> bool:
    """Bridge speaks STARTTLS on its IMAP port; 143 is STARTTLS everywhere."""
    return is_bridge() or port in (143, BRIDGE_IMAP_PORT)
