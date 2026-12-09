"""Proton Mail through Bridge: the certificate pin, the read-only cursor, the opt-out
address filter, and replies tied to requests by Message-ID."""

import hashlib
import imaplib
import os
import smtplib
import sys
from pathlib import Path

import pytest

from unlist import settings as S
from unlist.requests import engine, inbox, mailer, mailtls
from unlist.requests.mailer import FakeMailer

sys.path.insert(0, str(Path(__file__).parent))  # the suite imports tests in importlib mode
from test_review_requests import RecordingFetcher, make_subject

CERT = b"bridge-cert-der"
PIN = hashlib.sha256(CERT).hexdigest()
OPT = "optouts@example.net"
ALL = [f.name for f in S.FIELDS]


class FakeSock:
    def getpeercert(self, binary_form=False):
        return CERT if binary_form else {}


@pytest.fixture
def bridge(data_dir, monkeypatch):
    """Bridge selected, no other mailbox setting in the environment, none left after."""
    before = {name: os.environ.get(name) for name in ALL}
    for name in ALL:
        os.environ.pop(name, None)
    monkeypatch.setattr(S, "_applied", {})
    os.environ["UNLIST_MAIL_PROVIDER"] = "proton-bridge"
    yield data_dir
    for name, value in before.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


# --- the pin ------------------------------------------------------------------------


def test_pin_refuses_before_any_password_when_unset_or_different(bridge):
    with pytest.raises(mailtls.PinError) as exc:
        mailtls.check_pin(FakeSock())
    assert exc.value.seen == PIN and "no Bridge certificate is pinned" in str(exc.value)
    os.environ["UNLIST_BRIDGE_CERT_SHA256"] = "ab" * 32
    with pytest.raises(mailtls.PinError, match="not the pinned one"):
        mailtls.check_pin(FakeSock())
    os.environ["UNLIST_BRIDGE_CERT_SHA256"] = ":".join(PIN[i : i + 2] for i in range(0, 64, 2))
    assert mailtls.check_pin(FakeSock()) == PIN


def test_ordinary_providers_keep_normal_verification(data_dir, monkeypatch):
    monkeypatch.delenv("UNLIST_MAIL_PROVIDER", raising=False)
    ctx = mailtls.context()
    assert ctx.check_hostname and ctx.verify_mode.name == "CERT_REQUIRED"
    assert mailtls.check_pin(None) == ""


def test_settings_validate_provider_and_fingerprint(bridge):
    assert S.validate("UNLIST_MAIL_PROVIDER", "Proton-Bridge") == "proton-bridge"
    with pytest.raises(S.SettingsError):
        S.validate("UNLIST_MAIL_PROVIDER", "gmail")
    assert S.validate("UNLIST_BRIDGE_CERT_SHA256", PIN.upper()) == PIN
    with pytest.raises(S.SettingsError):
        S.validate("UNLIST_BRIDGE_CERT_SHA256", "abc")


# --- SMTP ---------------------------------------------------------------------------


class FakeSmtp:
    log: list = []

    def __init__(self, host, port, timeout=None):
        FakeSmtp.log = [("connect", host, port)]
        self.sock = None

    def ehlo(self):
        pass

    def starttls(self, context=None):
        FakeSmtp.log.append(("starttls", context.verify_mode.name))
        self.sock = FakeSock()

    def login(self, user, password):
        FakeSmtp.log.append(("login", user))

    def send_message(self, msg):
        FakeSmtp.log.append(("send", msg["From"]))

    def quit(self):
        pass

    def close(self):
        pass


def test_smtp_through_bridge_checks_the_pin_before_signing_in(bridge, monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    os.environ.update(
        UNLIST_SMTP_HOST="homeserver.example.ts.net",
        UNLIST_SMTP_USER="me@proton.me",
        UNLIST_SMTP_PASSWORD="bridge-pw",
        UNLIST_FROM_ADDRESS=OPT,
    )
    s = mailer.SmtpSettings.from_env()
    assert s.port == mailtls.BRIDGE_SMTP_PORT and s.from_address == OPT
    with pytest.raises(mailtls.PinError):
        mailer.Mailer(s).send("privacy@broker.example", "Delete me", "body", "UNLIST-ABCDEF")
    assert not any(step[0] == "login" for step in FakeSmtp.log)

    # The Settings check pins the certificate it sees, then signs in.
    ok, said = S.check_smtp()
    assert ok and PIN in said and S.load()["UNLIST_BRIDGE_CERT_SHA256"] == PIN
    msg_id = mailer.Mailer(s).send("privacy@broker.example", "Delete me", "body", "UNLIST-ABCDEF")
    assert msg_id.endswith("@example.net>")
    assert ("send", OPT) in FakeSmtp.log


def test_a_changed_certificate_is_never_repinned_by_the_check(bridge, monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    S.save({"UNLIST_BRIDGE_CERT_SHA256": "ab" * 32})
    os.environ.update(UNLIST_SMTP_HOST="h", UNLIST_SMTP_USER="u@x.net", UNLIST_SMTP_PASSWORD="p")
    ok, said = S.check_smtp()
    assert not ok and "not the pinned one" in said
    assert S.load()["UNLIST_BRIDGE_CERT_SHA256"] == "ab" * 32


# --- IMAP ---------------------------------------------------------------------------


def raw(uid, to, *, in_reply_to="", subject="Re: your request"):
    head = f"From: privacy@helpdesk.example\r\nTo: {to}\r\nSubject: {subject}\r\n"
    if in_reply_to:
        head += f"In-Reply-To: {in_reply_to}\r\n"
    return (head + "\r\nYour information has been removed.\r\n").encode()


class BridgeImap:
    """Bridge's IMAP: plain connection, STARTTLS, folders INBOX and Spam."""

    mail = {"INBOX": {}, "Spam": {}}
    searches: list = []
    log: list = []

    def __init__(self, host, port, timeout=None):
        BridgeImap.log = [("connect", host, port)]
        self.sock = None
        self.folder = None

    def starttls(self, ssl_context=None):
        BridgeImap.log.append(("starttls", ssl_context.verify_mode.name))
        self.sock = FakeSock()

    def login(self, user, password):
        BridgeImap.log.append(("login", user))

    def select(self, folder, readonly=False):
        assert readonly
        self.folder = folder.strip('"')
        return ("OK", [b"1"]) if self.folder in self.mail else ("NO", [b"no such folder"])

    def response(self, code):
        if code == "UIDNEXT":
            return code, [str(max(self.mail[self.folder] or {0: 0}) + 1).encode()]
        return code, [b"9"]

    def uid(self, command, *args):
        box = self.mail[self.folder]
        if command == "search":
            BridgeImap.searches.append(args[1:])
            first = args[1]
            low = int(first.split()[1].split(":")[0]) if first.startswith("UID") else 1
            hits = [u for u in sorted(box) if u >= low] or sorted(box)[-1:]
            return "OK", [" ".join(map(str, hits)).encode()]
        if command == "fetch":
            assert "PEEK" in args[1]
            return "OK", [(b"x", box[int(args[0])]), b")"]
        raise AssertionError(f"the mailbox must not be changed: {command}")

    def logout(self):
        pass


def bridge_inbox(monkeypatch):
    monkeypatch.setattr(imaplib, "IMAP4", BridgeImap)
    os.environ.update(
        UNLIST_IMAP_HOST="homeserver.example.ts.net",
        UNLIST_IMAP_USER="me@proton.me",
        UNLIST_IMAP_PASSWORD="bridge-pw",
        UNLIST_FROM_ADDRESS=OPT,
        UNLIST_BRIDGE_CERT_SHA256=PIN,
    )
    s = inbox.ImapSettings.from_env()
    assert s.port == mailtls.BRIDGE_IMAP_PORT and s.folders == ["INBOX", "Spam"]
    assert s.watch == OPT
    return s


def test_bridge_inbox_reads_only_opt_out_mail_and_ties_replies_by_message_id(
    bridge, conn, monkeypatch
):
    make_subject(conn)
    r = engine.draft_request(conn, "me", "spokeo", (), channel="email")
    engine.approve(conn, [r["id"]])
    engine.send_approved(conn, FakeMailer(), [r["id"]])
    sent = engine.get(conn, r["id"])
    assert sent["message_id"] == "<fake-1@unlist.local>"

    BridgeImap.mail = {
        "INBOX": {
            1: raw(1, "me@proton.me", subject="Personal mail"),  # not to the opt-out address
            2: raw(2, OPT, in_reply_to=sent["message_id"]),  # no tag, a ticketing domain
        },
        "Spam": {},
    }
    s = bridge_inbox(monkeypatch)
    monkeypatch.setattr("unlist.scanners.brokers.run.make_fetcher", lambda: RecordingFetcher())
    results, problems = inbox.poll(conn, s)
    assert problems == []
    assert [x["request_id"] for x in results] == [r["id"]]
    assert engine.get(conn, r["id"])["state"] == "completed"
    assert BridgeImap.log.index(("starttls", "CERT_NONE")) < BridgeImap.log.index(
        ("login", "me@proton.me")
    )
    assert all(f'OR TO "{OPT}" CC "{OPT}"' in q for q in BridgeImap.searches)

    # Nothing new: the next poll reads nothing, even though nothing was marked read.
    assert inbox.poll(conn, s) == ([], [])
    BridgeImap.mail["Spam"][1] = raw(1, OPT, subject="Late reply")
    results, _ = inbox.poll(conn, s)
    assert [x["subject"] for x in results] == ["Late reply"]


def test_first_look_at_an_empty_window_starts_from_the_newest(bridge, conn, monkeypatch):
    BridgeImap.mail = {"INBOX": {}, "Spam": {}}
    s = bridge_inbox(monkeypatch)
    monkeypatch.setattr(
        inbox.ImapInbox, "_search", lambda self, after: [] if after is None else [7]
    )
    BridgeImap.mail["INBOX"] = {6: raw(6, OPT)}
    results, _ = inbox.poll(conn, s)
    assert results == []
    assert inbox.load_cursors(conn)["homeserver.example.ts.net/me@proton.me/INBOX/9"] == 6


def test_a_missing_folder_is_a_problem_not_a_failure(bridge, conn, monkeypatch):
    BridgeImap.mail = {"INBOX": {}}
    s = bridge_inbox(monkeypatch)
    results, problems = inbox.poll(conn, s)
    assert results == [] and problems == ["cannot open mailbox folder 'Spam'"]
