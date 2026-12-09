"""What the removal requests page shows: requests grouped by what happens next.

The page used to be a table of every request with its raw state, plus forms that asked for
broker ids and request ids by hand. It is now a run of stages, each one a step the person
takes or waits on: read and approve, send, wait for the broker, deal with what needs them,
and what is done. This module turns rows into those stages and says, when nothing can be
drafted, why not.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date

from unlist.catalog import Catalog, load_catalog
from unlist.core.timeutil import parse_dt, today
from unlist.requests import engine
from unlist.requests.basis import all_bases
from unlist.scanners.brokers import findings as F
from unlist.subjects import SubjectRepo

CHANNELS = {
    "email": "Email",
    "form": "Web form",
    "mail": "Postal letter",
    "drop": "California DROP",
    "manual": "By hand",
}

STATE_LABELS = {
    "drafted": "Draft",
    "approved": "Approved",
    "sent": "Sent",
    "submitted": "Submitted",
    "awaiting_verification": "Confirm by link",
    "acknowledged": "Acknowledged",
    "completed": "Broker says done",
    "verified_removed": "Removed",
    "failed": "Refused or bounced",
    "reappeared": "Came back",
    "cancelled": "Cancelled",
    "overdue": "Overdue",
}

# Stage key, title, what the person does there, and the states it holds.
STAGES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    (
        "review",
        "Read and approve",
        "Nothing goes out until you approve it. Open a letter to read or edit it.",
        ("drafted",),
    ),
    (
        "ready",
        "Ready to go",
        "Approved. Emails go out from your opt-out mailbox; forms and letters you finish yourself.",
        ("approved",),
    ),
    (
        "needs",
        "Needs you",
        "A broker asked for something, refused, went quiet past its deadline, or listed you again.",
        ("awaiting_verification", "overdue", "failed", "reappeared"),
    ),
    (
        "waiting",
        "Waiting on the broker",
        "Sent. Replies in the opt-out mailbox move these along on their own.",
        ("sent", "submitted", "acknowledged"),
    ),
    (
        "done",
        "Done",
        "The broker says it is done, or a check showed the listing gone.",
        ("completed", "verified_removed"),
    ),
)

_NEEDS_WHY = {
    "awaiting_verification": "The broker sent a confirmation link that unlist could not follow safely. Open it yourself.",
    "overdue": "The legal deadline passed with no answer. Follow up or escalate.",
    "failed": "The broker refused, or the address bounced.",
    "reappeared": "The listing came back after removal.",
}


@dataclass
class Card:
    id: int
    subject_id: str
    broker_id: str
    broker_name: str
    channel: str
    channel_label: str
    basis_title: str
    state: str
    state_label: str
    to: str
    subject_line: str
    preview: str
    listings: int
    created: str
    sent: str
    deadline: str
    days_left: int | None
    why: str = ""
    last_event: str = ""
    rewritten_by: str = ""


@dataclass
class Stage:
    key: str
    title: str
    hint: str
    cards: list[Card] = field(default_factory=list)


@dataclass
class DraftSources:
    subject_id: str
    subject_label: str
    confirmed_brokers: int  # brokers with confirmed listings and no open request
    candidate_listings: int  # listings found but not yet confirmed or rejected
    scanned: bool  # any broker scan has stored findings for this subject


def _preview(body: str | None, limit: int = 220) -> str:
    """The letter's first real paragraph: past the salutation, before the identity block."""
    paras = [p.strip() for p in (body or "").split("\n\n") if p.strip()]
    for p in paras:
        first = p.splitlines()[0]
        if first.lower().startswith(("to ", "dear ", "subject:", "re:")) and len(paras) > 1:
            continue
        text = " ".join(p.split())
        return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
    return ""


def _days_left(deadline: str | None, now: date) -> int | None:
    dt = parse_dt(deadline) if deadline else None
    return (dt.date() - now).days if dt else None


def card(conn: sqlite3.Connection, r: sqlite3.Row, catalog: Catalog, now: date) -> Card:
    broker = catalog.get(r["broker_id"]) if r["broker_id"] in catalog else None
    basis = all_bases().get(r["basis"])
    events = engine.events_for(conn, r["id"])
    rewritten = next(
        (e["detail"] or "" for e in reversed(events) if e["kind"] == "letter_rewritten"), ""
    )
    last = next((e for e in reversed(events) if not e["kind"].startswith("state:")), None)
    name = (
        broker.name if broker else r["broker_id"].replace("account:", "").replace("-", " ").title()
    )
    return Card(
        id=r["id"],
        subject_id=r["subject_id"],
        broker_id=r["broker_id"],
        broker_name=name,
        channel=r["channel"],
        channel_label=CHANNELS.get(r["channel"], r["channel"]),
        basis_title=basis.title if basis else r["basis"],
        state=r["state"],
        state_label=STATE_LABELS.get(r["state"], r["state"]),
        to=r["to_address"] or r["form_url"] or r["drop_id"] or "",
        subject_line=r["subject_line"] or "",
        preview=_preview(r["body"]),
        listings=len(json.loads(r["listings_json"] or "[]")),
        created=(r["created_at"] or "")[:10],
        sent=(r["sent_at"] or "")[:10],
        deadline=(r["deadline"] or "")[:10],
        days_left=_days_left(r["deadline"], now),
        why=_NEEDS_WHY.get(r["state"], ""),
        last_event=(last["detail"] or last["kind"]) if last else "",
        rewritten_by=rewritten.split(";")[0].removeprefix("by ") if rewritten else "",
    )


def stages(
    conn: sqlite3.Connection, subject_id: str | None = None
) -> tuple[list[Stage], list[Card]]:
    """The stages in page order, and the cancelled requests kept apart."""
    catalog = load_catalog()
    now = today()
    out = [Stage(k, t, h) for k, t, h, _ in STAGES]
    by_state = {s: out[i] for i, (_, _, _, states) in enumerate(STAGES) for s in states}
    cancelled: list[Card] = []
    for r in engine.list_for(conn, subject_id):
        c = card(conn, r, catalog, now)
        if r["state"] == "cancelled":
            cancelled.append(c)
        elif r["state"] in by_state:
            by_state[r["state"]].cards.append(c)
    for st in out:
        if st.key in ("waiting", "needs"):
            st.cards.sort(key=lambda c: (c.days_left is None, c.days_left or 0))
        else:
            st.cards.sort(key=lambda c: -c.id)
    return out, sorted(cancelled, key=lambda c: -c.id)


def draft_sources(conn: sqlite3.Connection) -> list[DraftSources]:
    """Per subject: how many letters "Draft from my listings" would write right now, and
    if none, enough to say why."""
    out = []
    for s in SubjectRepo(conn).list():
        brokers: set[str] = set()
        candidates = 0
        rows = F.list_for(conn, s.id)
        for row in rows:
            if row["status"] in ("confirmed", "reappeared"):
                brokers.add(row["broker_id"])
            elif row["status"] == "candidate":
                candidates += 1
        ready = sum(1 for b in brokers if not engine.open_for_broker(conn, s.id, b))
        out.append(DraftSources(s.id, s.label, ready, candidates, bool(rows)))
    return out
