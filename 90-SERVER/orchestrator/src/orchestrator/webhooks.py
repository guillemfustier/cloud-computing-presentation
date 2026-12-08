"""Delivery of events to the web platform, signed with HMAC-SHA256."""
import hashlib
import hmac
import json
import logging
from datetime import timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from .db import EventRow, utcnow

log = logging.getLogger(__name__)


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def deliver_pending(db: DbSession, url: str | None, secret: str, max_attempts: int, limit: int = 50) -> int:
    """Try to send due events. Returns how many were delivered. Without a URL, events stay stored."""
    if not url:
        return 0
    now = utcnow()
    rows = db.scalars(
        select(EventRow)
        .where(EventRow.delivered.is_(False), EventRow.attempts < max_attempts, EventRow.next_attempt_at <= now)
        .order_by(EventRow.created_at)
        .limit(limit)
    ).all()
    sent = 0
    with httpx.Client(timeout=5.0) as client:
        for row in rows:
            body = json.dumps(row.payload, separators=(",", ":")).encode()
            try:
                r = client.post(
                    url,
                    content=body,
                    headers={"Content-Type": "application/json", "X-Signature": sign(body, secret)},
                )
                r.raise_for_status()
                row.delivered = True
                sent += 1
            except httpx.HTTPError as e:
                row.attempts += 1
                row.last_error = str(e)[:500]
                # 10 s, 20 s, 40 s ... capped at 10 min
                row.next_attempt_at = now + timedelta(seconds=min(600, 10 * 2 ** (row.attempts - 1)))
                log.warning("webhook %s failed (attempt %d): %s", row.id, row.attempts, e)
    db.commit()
    return sent
