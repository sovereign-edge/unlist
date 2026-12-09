"""Settings a person changes in the app: API keys, the opt-out mailbox, the send cap.

They live in <data dir>/settings.json, mode 0600, beside the database that already holds
everything personal. The rest of the code reads the process environment, so loading a
setting means putting it there. A value already in the environment (the shell, a .env
file in a source checkout, a launchd job) wins over the file, and the Settings page says
so instead of pretending the saved value is in use.

Secret values are write-only from the app's point of view: the page shows whether one is
set, never the value.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from unlist import paths


@dataclass(frozen=True)
class Field:
    name: str  # the environment variable the rest of the code reads
    label: str
    group: str
    secret: bool = False
    help: str = ""
    placeholder: str = ""
    kind: str = "text"  # text | number | email


GROUPS = (
    (
        "mailbox",
        "Opt-out mailbox",
        "Removal emails are sent from here and replies are read from here. Use a mailbox or "
        "address made for this job, never your main address. Most providers need an app "
        "password. For Proton Mail, set the provider to proton-bridge and point the servers "
        "at Proton Mail Bridge; only mail to the opt-out address is read, and nothing in the "
        "mailbox is changed or marked read.",
    ),
    (
        "breaches",
        "Breach sources",
        "Optional. Without keys the free sources are used: the public breach list, LeakCheck "
        "and XposedOrNot.",
    ),
    (
        "mentions",
        "Web mentions",
        "Optional. Needed only for the web-mention search.",
    ),
    ("sending", "Sending", "How fast approved requests go out."),
    (
        "remote",
        "Remote access",
        "Off unless a private address is set. Lets devices you pair reach this unlist over "
        "Tailscale. Your data stays on this computer; nothing is hosted.",
    ),
)

FIELDS: tuple[Field, ...] = (
    Field(
        "UNLIST_MAIL_PROVIDER",
        "Mail provider",
        "mailbox",
        placeholder="proton-bridge",
        help="Leave empty for an ordinary provider. proton-bridge: Proton Mail through Bridge "
        "(ports 1025 and 1143, its certificate pinned).",
    ),
    Field("UNLIST_SMTP_HOST", "Outgoing server (SMTP)", "mailbox", placeholder="smtp.example.com"),
    Field(
        "UNLIST_SMTP_PORT",
        "SMTP port",
        "mailbox",
        kind="number",
        placeholder="587",
        help="587 (STARTTLS) or 465 (TLS).",
    ),
    Field(
        "UNLIST_SMTP_USER",
        "Mailbox address",
        "mailbox",
        kind="email",
        placeholder="optouts@example.com",
    ),
    Field(
        "UNLIST_SMTP_PASSWORD",
        "Mailbox password",
        "mailbox",
        secret=True,
        help="An app password if your provider offers them.",
    ),
    Field(
        "UNLIST_FROM_NAME",
        "Name on requests",
        "mailbox",
        help="Your name as it should appear in the From line.",
    ),
    Field(
        "UNLIST_FROM_ADDRESS",
        "From address",
        "mailbox",
        kind="email",
        help="Only if it differs from the mailbox address.",
    ),
    Field("UNLIST_IMAP_HOST", "Incoming server (IMAP)", "mailbox", placeholder="imap.example.com"),
    Field("UNLIST_IMAP_PORT", "IMAP port", "mailbox", kind="number", placeholder="993"),
    Field(
        "UNLIST_IMAP_FOLDER",
        "Folders to read",
        "mailbox",
        placeholder="INBOX",
        help="Separate several with commas. Proton default: INBOX, Spam.",
    ),
    Field(
        "UNLIST_WATCH_ADDRESS",
        "Only read mail to",
        "mailbox",
        kind="email",
        help="For a mailbox that also holds other mail. With proton-bridge it defaults to the "
        "From address.",
    ),
    Field(
        "UNLIST_BRIDGE_CERT_SHA256",
        "Pinned Bridge certificate",
        "mailbox",
        placeholder="set by the mailbox check",
        help="SHA-256 of Bridge's certificate. The first mailbox check fills it in; clear it "
        "only if you reinstalled Bridge.",
    ),
    Field(
        "UNLIST_IMAP_USER",
        "IMAP user",
        "mailbox",
        help="Only if it differs from the mailbox address.",
    ),
    Field(
        "UNLIST_IMAP_PASSWORD",
        "IMAP password",
        "mailbox",
        secret=True,
        help="Only if it differs from the mailbox password.",
    ),
    Field(
        "HIBP_API_KEY",
        "Have I Been Pwned key",
        "breaches",
        secret=True,
        help="Adds per-address lookups and pastes. A Pwned 1 plan is enough for one person.",
    ),
    Field(
        "LEAKCHECK_API_KEY",
        "LeakCheck Pro key",
        "breaches",
        secret=True,
        help="Adds phone-number lookups. Leaked values are dropped before storage.",
    ),
    Field(
        "BRAVE_API_KEY",
        "Brave Search key",
        "mentions",
        secret=True,
        help="Results are shown live and never stored.",
    ),
    Field(
        "UNLIST_SEND_DAILY_CAP",
        "Emails per day",
        "sending",
        kind="number",
        placeholder="40",
        help="A large approved batch goes out over several days, so the mailbox is not flagged.",
    ),
    Field(
        "UNLIST_REMOTE_HOST",
        "Private address of this computer",
        "remote",
        placeholder="my-mac.example-tailnet.ts.net",
        help="Its Tailscale name, ending in .ts.net. Leave empty to keep remote access off.",
    ),
    Field(
        "UNLIST_REMOTE_PORT",
        "Port for the private link",
        "remote",
        kind="number",
        placeholder="8788",
        help="Stays on this computer; only Tailscale connects to it.",
    ),
)

BY_NAME = {f.name: f for f in FIELDS}
_PORTS = ("UNLIST_SMTP_PORT", "UNLIST_IMAP_PORT", "UNLIST_REMOTE_PORT")

# What this module last put into the environment. A variable whose current value is not
# the one recorded here was set by something else, and that something else wins.
_applied: dict[str, str] = {}


class SettingsError(ValueError):
    pass


def settings_path() -> Path:
    return paths.data_dir() / "settings.json"


def load() -> dict[str, str]:
    """The saved settings. A missing or unreadable file is the same as no settings."""
    p = settings_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: str(v) for k, v in raw.items() if k in BY_NAME and str(v) != ""}


def _write(values: dict[str, str]) -> None:
    p = settings_path()
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".settings-", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(values, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    paths.make_private(p)


def is_overridden(name: str) -> bool:
    """True when the environment holds a value for name that this module did not put there."""
    current = os.environ.get(name)
    return current is not None and current != _applied.get(name)


def apply_to_env() -> None:
    """Load the saved settings into the environment without displacing anything already
    there. Safe to call again after a save: values this module set are refreshed."""
    saved = load()
    for name in BY_NAME:
        if is_overridden(name):
            continue
        value = saved.get(name)
        if value is None:
            if name in _applied:
                os.environ.pop(name, None)
                _applied.pop(name, None)
        else:
            os.environ[name] = value
            _applied[name] = value


def validate(name: str, value: str) -> str:
    """The value as it should be stored, or SettingsError saying what is wrong with it."""
    field = BY_NAME.get(name)
    if field is None:
        raise SettingsError(f"{name} is not a setting")
    value = value.strip()
    if any(ch in value for ch in "\r\n\x00"):
        raise SettingsError(f"{field.label}: line breaks are not allowed")
    if len(value) > 500:
        raise SettingsError(f"{field.label}: too long")
    if not value:
        return ""
    if field.kind == "number":
        try:
            number = int(value)
        except ValueError:
            raise SettingsError(f"{field.label}: {value!r} is not a whole number") from None
        if name in _PORTS and not 1 <= number <= 65535:
            raise SettingsError(f"{field.label}: a port is a number from 1 to 65535")
        if name == "UNLIST_SEND_DAILY_CAP" and not 0 <= number <= 500:
            raise SettingsError(f"{field.label}: choose a number from 0 to 500")
        return str(number)
    if field.kind == "email" and ("@" not in value or " " in value):
        raise SettingsError(f"{field.label}: {value!r} is not an email address")
    if name == "UNLIST_MAIL_PROVIDER":
        from unlist.requests.mailtls import PROVIDERS

        value = value.lower()
        if value not in PROVIDERS:
            raise SettingsError(f"{field.label}: leave it empty or write proton-bridge")
    if name == "UNLIST_BRIDGE_CERT_SHA256":
        from unlist.requests.mailtls import normalise_fingerprint

        value = normalise_fingerprint(value)
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise SettingsError(f"{field.label}: a SHA-256 fingerprint is 64 hex digits")
    if name.endswith("_HOST") and (" " in value or "/" in value):
        raise SettingsError(f"{field.label}: give the server name only, such as smtp.example.com")
    return value


def save(updates: dict[str, str], clear: tuple[str, ...] | list[str] = ()) -> list[str]:
    """Merge updates into the saved settings and return the names that changed.

    An empty value for an ordinary field removes it. An empty value for a secret leaves
    the stored secret alone, because the page never shows it; a secret is removed only by
    naming it in clear. Everything is validated before anything is written.
    """
    current = load()
    new = dict(current)
    for name in clear:
        if name not in BY_NAME:
            raise SettingsError(f"{name} is not a setting")
        new.pop(name, None)
    for name, raw in updates.items():
        value = validate(name, raw)
        if value:
            new[name] = value
        elif not BY_NAME[name].secret:
            new.pop(name, None)
    changed = sorted(n for n in BY_NAME if current.get(n) != new.get(n))
    if changed:
        _write(new)
        apply_to_env()
    return changed


@dataclass(frozen=True)
class FieldState:
    field: Field
    value: str  # empty for secrets, always
    is_set: bool
    overridden: bool  # the environment supplies this one; the saved value is not in use
    in_effect: bool  # some value, from either place, is in the environment


def describe() -> list[FieldState]:
    """Every setting with what the page may show about it. No secret value leaves here."""
    saved = load()
    out = []
    for f in FIELDS:
        stored = saved.get(f.name, "")
        out.append(
            FieldState(
                field=f,
                value="" if f.secret else stored,
                is_set=bool(stored),
                overridden=is_overridden(f.name),
                in_effect=bool(os.environ.get(f.name)),
            )
        )
    return out


# connection checks ----------------------------------------------------------------------


def _pin_first(check):
    """Run a mailbox check; for Proton Mail Bridge with no certificate pinned yet, pin the
    one the server shows and check again. The person started the check from their own
    Settings page and the link to Bridge runs over Tailscale, so the first certificate seen
    is the one to trust. A certificate that differs from a saved pin is never replaced."""
    from unlist.requests.mailtls import PinError, pinned_fingerprint

    try:
        return check()
    except PinError as exc:
        if pinned_fingerprint() or not exc.seen or is_overridden("UNLIST_BRIDGE_CERT_SHA256"):
            return False, str(exc)
        save({"UNLIST_BRIDGE_CERT_SHA256": exc.seen})
        ok, message = check()
        if ok:
            message += f" Pinned Bridge's certificate, SHA-256 {exc.seen}."
        return ok, message


def check_smtp(timeout: float = 15.0) -> tuple[bool, str]:
    """Sign in to the outgoing server and leave. No message is sent."""
    import smtplib

    from unlist.requests.mailer import ConfigError, SmtpSettings, connect
    from unlist.requests.mailtls import PinError

    try:
        s = SmtpSettings.from_env()
    except ConfigError as exc:
        return False, str(exc)
    if s is None:
        return False, "Fill in the outgoing server, the mailbox address and the password first."

    def attempt() -> tuple[bool, str]:
        try:
            smtp = connect(s, timeout=timeout)
            with contextlib.suppress(smtplib.SMTPException, OSError):
                smtp.quit()
        except PinError:
            raise
        except smtplib.SMTPAuthenticationError:
            return False, f"{s.host} refused the sign-in. Check the address and the password."
        except (smtplib.SMTPException, OSError) as exc:
            return False, f"Could not reach {s.host}:{s.port}: {_short(exc)}"
        return True, f"Signed in to {s.host} as {s.user}. Nothing was sent."

    return _pin_first(attempt)


def check_imap(timeout: float = 15.0) -> tuple[bool, str]:
    """Sign in to the incoming server and open each folder read-only."""
    import imaplib

    from unlist.requests import inbox
    from unlist.requests.mailer import ConfigError
    from unlist.requests.mailtls import PinError

    try:
        s = inbox.ImapSettings.from_env()
    except ConfigError as exc:
        return False, str(exc)
    if s is None:
        return False, "Fill in the incoming server, the mailbox address and the password first."

    def attempt() -> tuple[bool, str]:
        try:
            with inbox.ImapInbox(s, timeout=timeout) as box:
                opened = [f for f in s.folders if box.open_folder(f) is not None]
                problems = list(box.problems)
        except PinError:
            raise
        except imaplib.IMAP4.error as exc:
            return False, f"{s.host} refused the sign-in: {_short(exc)}"
        except OSError as exc:
            return False, f"Could not reach {s.host}:{s.port}: {_short(exc)}"
        if not opened:
            return False, "Signed in, but " + "; ".join(problems)
        watching = f" Only mail to {s.watch} is read." if s.watch else ""
        absent = [f for f in s.folders if f not in opened]
        missing = f" Not found: {', '.join(absent)}." if absent else ""
        return True, (
            f"Signed in to {s.host}; opened {', '.join(opened)}.{missing}{watching} "
            "Nothing was changed."
        )

    return _pin_first(attempt)


def check_hibp() -> tuple[bool, str]:
    """Ask Have I Been Pwned what the key's plan allows."""
    from unlist.scanners.breaches.hibp import HibpClient
    from unlist.scanners.breaches.run import make_fetcher

    key = os.environ.get("HIBP_API_KEY")
    if not key:
        return False, "No Have I Been Pwned key is set."
    r, plan = HibpClient(make_fetcher(), key).subscription()
    if plan:
        extra = "includes stealer logs" if plan.get("stealer_logs") else "no stealer logs"
        return True, f"Key accepted: {plan.get('name') or 'plan'}, {extra}."
    if r.status == 401:
        return False, "Have I Been Pwned rejected the key."
    return False, f"Could not check the key: {r.reason or r.error or r.status}"


def check_browser() -> tuple[bool, str]:
    """Start the browser the people-search scan and the form helper use, load an empty
    page and close it. Uses a throwaway profile, so nothing of yours is touched."""
    import tempfile

    from unlist.scanners.brokers.browser import BrowserSession, BrowserUnavailable

    with tempfile.TemporaryDirectory(prefix="unlist-browser-check-") as tmp:
        session = BrowserSession(profile_dir=Path(tmp) / "browser", headless=True)
        try:
            session.start()
            page = session._ctx.new_page()
            page.goto("about:blank")
            page.close()
        except BrowserUnavailable as exc:
            return False, str(exc)
        except Exception as exc:
            return False, f"The browser started but did not respond: {_short(exc)}"
        finally:
            session.close()
    return True, (
        f"{session.browser_name} started and closed. unlist drives it with its own "
        "profile, apart from your everyday one."
    )


def _short(exc: BaseException) -> str:
    text = str(exc) or exc.__class__.__name__
    return text if len(text) <= 160 else text[:159] + "…"
