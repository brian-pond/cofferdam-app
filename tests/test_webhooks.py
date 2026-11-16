"""Tests for cofferdam_app.webhooks — Webhook Request Log before_insert interception.

BR-DECISION-003..010.
BR-TEST-004: runs without a Frappe bench.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from cofferdam import loads_policy
from cofferdam_app.webhooks import before_insert_webhook_request_log

# ---------------------------------------------------------------------------
# Inline policies
# ---------------------------------------------------------------------------

_STAGING_NO_WEBHOOKS = 'environment = "staging"\n'

_STAGING_WEBHOOKS_ALLOWED = """
environment = "staging"
[integrations.frappe_webhooks]
kind = "webhook"
enabled = true
allowed_hosts = ["hooks.example.com"]
allowed_methods = ["POST"]
allowed_operations = ["deliver"]
"""

_STAGING_WEBHOOKS_WRONG_HOST = """
environment = "staging"
[integrations.frappe_webhooks]
kind = "webhook"
enabled = true
allowed_hosts = ["hooks.example.com"]
allowed_methods = ["POST"]
allowed_operations = ["deliver"]
"""

_STAGING_WEBHOOKS_DISABLED = """
environment = "staging"
[integrations.frappe_webhooks]
kind = "webhook"
enabled = false
allowed_hosts = ["hooks.example.com"]
allowed_methods = ["POST"]
allowed_operations = ["deliver"]
"""

_PRODUCTION = 'environment = "production"\n'


def _policy(toml: str) -> Any:
    return loads_policy(toml)


def _webhook_doc(url: str) -> SimpleNamespace:
    return SimpleNamespace(url=url)


# ---------------------------------------------------------------------------
# Fail-closed: missing policy (ADR-0005)
# ---------------------------------------------------------------------------


def test_no_policy_throws(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing policy file → frappe.throw() called; delivery blocked (ADR-0005)."""
    monkeypatch.setattr("cofferdam_app.webhooks.get_policy", lambda _site: None)
    doc = _webhook_doc("https://hooks.example.com/endpoint")
    with pytest.raises(Exception, match="cofferdam:"):
        before_insert_webhook_request_log(doc)


# ---------------------------------------------------------------------------
# Production pass-through
# ---------------------------------------------------------------------------


def test_production_passes_through(monkeypatch: pytest.MonkeyPatch) -> None:
    """Production environment: hook is a no-op — delivery proceeds unblocked."""
    monkeypatch.setattr(
        "cofferdam_app.webhooks.get_policy", lambda _site: _policy(_PRODUCTION)
    )
    doc = _webhook_doc("https://hooks.example.com/endpoint")
    before_insert_webhook_request_log(doc)  # must not raise


# ---------------------------------------------------------------------------
# Unknown integration — fail closed (BR-DECISION-003)
# ---------------------------------------------------------------------------


def test_unknown_integration_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-DECISION-003: no [integrations.frappe_webhooks] section → delivery blocked."""
    monkeypatch.setattr(
        "cofferdam_app.webhooks.get_policy", lambda _site: _policy(_STAGING_NO_WEBHOOKS)
    )
    doc = _webhook_doc("https://hooks.example.com/endpoint")
    with pytest.raises(Exception, match="cofferdam:"):
        before_insert_webhook_request_log(doc)


# ---------------------------------------------------------------------------
# Disabled integration (BR-DECISION-004)
# ---------------------------------------------------------------------------


def test_disabled_integration_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-DECISION-004: frappe_webhooks integration present but disabled → blocked."""
    monkeypatch.setattr(
        "cofferdam_app.webhooks.get_policy",
        lambda _site: _policy(_STAGING_WEBHOOKS_DISABLED),
    )
    doc = _webhook_doc("https://hooks.example.com/endpoint")
    with pytest.raises(Exception, match="cofferdam:"):
        before_insert_webhook_request_log(doc)


# ---------------------------------------------------------------------------
# Host checks (BR-DECISION-010)
# ---------------------------------------------------------------------------


def test_allowed_host_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-DECISION-010: host in allowed_hosts → delivery proceeds."""
    monkeypatch.setattr(
        "cofferdam_app.webhooks.get_policy",
        lambda _site: _policy(_STAGING_WEBHOOKS_ALLOWED),
    )
    doc = _webhook_doc("https://hooks.example.com/api/notify")
    before_insert_webhook_request_log(doc)  # must not raise


def test_disallowed_host_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-DECISION-010: host not in allowed_hosts → delivery blocked."""
    monkeypatch.setattr(
        "cofferdam_app.webhooks.get_policy",
        lambda _site: _policy(_STAGING_WEBHOOKS_WRONG_HOST),
    )
    doc = _webhook_doc("https://production-endpoint.example.com/hook")
    with pytest.raises(Exception, match="cofferdam:"):
        before_insert_webhook_request_log(doc)


def test_empty_url_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empty URL yields no hostname; host check fails closed (BR-DECISION-010)."""
    monkeypatch.setattr(
        "cofferdam_app.webhooks.get_policy",
        lambda _site: _policy(_STAGING_WEBHOOKS_ALLOWED),
    )
    doc = _webhook_doc("")
    with pytest.raises(Exception, match="cofferdam:"):
        before_insert_webhook_request_log(doc)


# ---------------------------------------------------------------------------
# Pre-send checks: Frappe sends before inserting the request log
# ---------------------------------------------------------------------------

from cofferdam_app.webhooks import before_job, check_webhook_delivery  # noqa: E402

_ENQUEUE = "frappe.integrations.doctype.webhook.webhook.enqueue_webhook"


class _Row(dict[str, Any]):
    """Stands in for a Webhook document or Frappe's cached webhook row (both have .get)."""


def _webhook(url: str, method: str = "POST") -> _Row:
    return _Row(name="WH-1", request_url=url, request_method=method, is_dynamic_url=0)


def _use(monkeypatch: pytest.MonkeyPatch, toml: str | None) -> None:
    policy = _policy(toml) if toml is not None else None
    monkeypatch.setattr("cofferdam_app.webhooks.get_policy", lambda _site: policy)


def _job(url: str) -> dict[str, Any]:
    return {"doc": object(), "webhook": _webhook(url)}


def test_before_job_blocks_disallowed_webhook(monkeypatch: pytest.MonkeyPatch) -> None:
    """A queued enqueue_webhook job is refused before the request when not permitted."""
    _use(monkeypatch, _STAGING_NO_WEBHOOKS)
    with pytest.raises(Exception, match="cofferdam:"):
        before_job(method=_ENQUEUE, kwargs=_job("https://hooks.example.com/x"))


def test_before_job_allows_permitted_webhook(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, _STAGING_WEBHOOKS_ALLOWED)
    before_job(method=_ENQUEUE, kwargs=_job("https://hooks.example.com/x"))


def test_before_job_ignores_other_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, None)
    before_job(method="frappe.email.queue.flush", kwargs={}, transaction_type="job")  # no raise


def test_webhook_method_is_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Webhook's own request method is checked, not a fixed POST."""
    _use(monkeypatch, _STAGING_WEBHOOKS_ALLOWED)
    with pytest.raises(Exception, match="cofferdam:"):
        check_webhook_delivery(object(), _webhook("https://hooks.example.com/x", method="PUT"))


def test_cached_row_loads_the_webhook(monkeypatch: pytest.MonkeyPatch) -> None:
    """Frappe enqueues a cached row with only the name; the document is loaded for its URL."""
    import frappe

    _use(monkeypatch, _STAGING_WEBHOOKS_ALLOWED)
    loaded = _webhook("https://evil.example.net/x")
    monkeypatch.setattr(frappe, "get_doc", lambda _dt, _name: loaded)
    with pytest.raises(Exception, match="cofferdam:"):
        check_webhook_delivery(object(), _Row(name="WH-1"))


def test_unrenderable_url_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """A dynamic URL that cannot be rendered is blocked (fail closed)."""
    import frappe

    _use(monkeypatch, _STAGING_WEBHOOKS_ALLOWED)
    broken = MagicMock(side_effect=ValueError("bad template"))
    monkeypatch.setattr(frappe, "render_template", broken)
    row = _webhook("https://{{ doc.x }}/")
    row["is_dynamic_url"] = 1
    with pytest.raises(Exception, match="cofferdam:"):
        check_webhook_delivery(object(), row)
