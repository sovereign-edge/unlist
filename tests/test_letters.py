"""Letters written by Claude through the connector or edited by hand, and the requests page
that groups requests by what happens next."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from unlist.app import requests_page as RP
from unlist.app.main import create_app
from unlist.app.views import back
from unlist.mcp import tools
from unlist.requests import engine
from unlist.requests.mailer import FakeMailer
from unlist.scanners.brokers import findings as F
from unlist.scanners.brokers.matcher import Candidate
from unlist.subjects import Consent, Identifier, Subject, SubjectRepo

ORIGIN = {"origin": "http://testserver", "host": "testserver"}


def seed(conn, confirmed=True):
    SubjectRepo(conn).add(
        Subject(
            id="me",
            label="Jane Doe",
            residency_state="CA",
            consent=Consent(
                holder="Jane",
                instrument="self-declaration: my own data",
                granted=date(2026, 1, 1),
                expires=date(2027, 1, 1),
            ),
            identifiers=[
                Identifier(
                    subject_id="me",
                    kind="name",
                    value="Jane Q Doe",
                    meta={"city": "Oakland", "state": "CA"},
                ),
                Identifier(subject_id="me", kind="email", value="jane@example.net"),
            ],
        )
    )
    fid, _ = F.upsert_candidate(
        conn,
        "me",
        "spokeo",
        Candidate(
            listing_url="https://www.spokeo.com/p/1",
            name_text="Jane Doe",
            score=0.9,
            places=["Oakland, CA"],
        ),
        None,
    )
    if confirmed:
        F.set_status(conn, fid, "confirmed")
    conn.commit()
    return fid


def email_draft(conn):
    fid = seed(conn)
    return engine.draft_request(conn, "me", "spokeo", [fid], channel="email")


@pytest.fixture
def client(data_dir, monkeypatch):
    monkeypatch.setenv("UNLIST_NO_NOTIFY", "1")
    with TestClient(create_app(allowed_hosts=("testserver",))) as c:
        yield c


# --- rewriting ----------------------------------------------------------------------


def test_rewrite_keeps_recipient_and_tag_and_needs_approval_again(conn, data_dir):
    r = email_draft(conn)
    engine.approve(conn, [r["id"]])
    new = engine.rewrite_letter(
        conn, r["id"], "To Spokeo:\n\nDelete my listing.", "Delete my data", by="claude"
    )
    assert new["state"] == "drafted" and new["approved_at"] is None
    assert new["to_address"] == r["to_address"] and new["basis"] == r["basis"]
    assert r["tag"] in new["subject_line"] and new["subject_line"].startswith("Delete my data")
    assert f"[{r['tag']}]" in new["body"]
    ev = [e for e in engine.events_for(conn, r["id"]) if e["kind"] == "letter_rewritten"]
    assert ev and "by claude" in ev[0]["detail"] and "approve it again" in ev[0]["detail"]


def test_rewrite_refuses_what_cannot_change(conn, data_dir):
    r = email_draft(conn)
    with pytest.raises(ValueError, match="empty"):
        engine.rewrite_letter(conn, r["id"], "   ")
    with pytest.raises(ValueError, match="one line"):
        engine.rewrite_letter(conn, r["id"], "text", "two\nlines")
    with pytest.raises(ValueError, match="longer"):
        engine.rewrite_letter(conn, r["id"], "x" * (engine.LETTER_MAX_CHARS + 1))
    engine.approve(conn, [r["id"]])
    engine.send_approved(conn, FakeMailer(), [r["id"]])
    with pytest.raises(ValueError, match="cannot change"):
        engine.rewrite_letter(conn, r["id"], "too late")
    form = engine.draft_request(conn, "me", "whitepages", [], channel="form")
    with pytest.raises(ValueError, match="no letter"):
        engine.rewrite_letter(conn, form["id"], "text")


# --- the connector ------------------------------------------------------------------


def test_connector_brief_then_write(conn, data_dir, monkeypatch):
    monkeypatch.setattr(tools, "_conn", lambda: conn)
    r = email_draft(conn)
    brief = tools.requests_letter_brief(r["id"])
    for needle in (
        "Spokeo",
        "1798.105",
        "https://www.spokeo.com/p/1",
        r["tag"],
        "requests_write_letter",
    ):
        assert needle in brief
    said = tools.requests_write_letter(r["id"], "To Spokeo:\n\nPlease delete listing p/1.")
    assert "waits for approval" in said
    assert "Please delete listing p/1." in engine.get(conn, r["id"])["body"]
    assert "Not saved" in tools.requests_write_letter(r["id"], "")
    assert "Nothing to draft" in tools.requests_draft(
        "me"
    ) and "requests_draft_blind" in tools.requests_draft("me")


# --- the page -----------------------------------------------------------------------


def test_stages_group_requests_by_what_happens_next(conn, data_dir):
    r = email_draft(conn)
    other = engine.draft_request(conn, "me", "whitepages", [], channel="email")
    engine.set_state(conn, other["id"], "overdue", "no answer")
    stages, cancelled = RP.stages(conn)
    by = {s.key: [c.id for c in s.cards] for s in stages}
    assert by["review"] == [r["id"]] and by["needs"] == [other["id"]]
    needs = next(s for s in stages if s.key == "needs").cards[0]
    assert needs.state_label == "Overdue" and "deadline passed" in needs.why
    review = next(s for s in stages if s.key == "review").cards[0]
    assert review.broker_name == "Spokeo" and review.preview and review.channel_label == "Email"
    assert cancelled == []


def test_draft_sources_say_why_nothing_can_be_drafted(conn, data_dir):
    seed(conn, confirmed=False)
    (src,) = RP.draft_sources(conn)
    assert src.confirmed_brokers == 0 and src.candidate_listings == 1 and src.scanned


def test_page_edit_and_redirects(client, conn):
    r = email_draft(conn)
    page = client.get("/requests").text
    assert "Read and approve" in page and "Spokeo" in page and "Have Claude write them" in page
    res = client.post(
        f"/requests/{r['id']}/edit-letter",
        data={"subject_line": "Delete me", "body": "To Spokeo:\n\nRemove p/1."},
        headers=ORIGIN,
        follow_redirects=True,
    )
    assert "Saved." in res.text and "written by you" in res.text
    res = client.post(
        f"/requests/{r['id']}/approve",
        data={"next": "https://evil.example/"},
        headers=ORIGIN,
        follow_redirects=False,
    )
    assert res.headers["location"].startswith(f"/requests/{r['id']}")
    res = client.post(
        f"/requests/{r['id']}/state",
        data={"state": "cancelled", "next": "/requests#review"},
        headers=ORIGIN,
        follow_redirects=False,
    )
    assert res.headers["location"] == "/requests?msg=Cancelled.#review"


def test_back_puts_the_message_before_the_anchor():
    assert back("/requests#ready", "ok").headers["location"] == "/requests?msg=ok#ready"
    assert back("/requests?subject=me", "ok").headers["location"] == "/requests?subject=me&msg=ok"
