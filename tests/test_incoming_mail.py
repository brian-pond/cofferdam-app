"""Tests for cofferdam_app.incoming_mail — Email Account pull interception.

BR-TEST-004: runs without a Frappe bench.
"""

from __future__ import annotations

from typing import Any

import pytest
from cofferdam import loads_policy
from cofferdam_app.incoming_mail import check_incoming_mail, incoming_host

_DEV_NO_INCOMING = 'environment = "dev"\n'

_DEV_INCOMING_ALLOWED = """
environment = "dev"
[integrations.frappe_email_incoming]
kind = "email"
enabled = true
allowed_hosts = ["imap.example.com"]
allowed_operations = ["receive"]
"""

_PRODUCTION = 'environment = "production"\n'


class _Account(dict[str, Any]):
    """Stands in for an Email Account document (has .get)."""


def _imap(host: str = "imap.example.com") -> _Account:
    return _Account(name="Support", service="", email_server=host)


def _use(monkeypatch: pytest.MonkeyPatch, toml: str | None) -> None:
    policy = loads_policy(toml) if toml is not None else None
    monkeypatch.setattr("cofferdam_app.incoming_mail.get_policy", lambda _site: policy)


def test_no_policy_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, None)
    with pytest.raises(Exception, match="cofferdam:"):
        check_incoming_mail(_imap())


def test_no_integration_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """A restored Email Account cannot pull without an explicit policy section."""
    _use(monkeypatch, _DEV_NO_INCOMING)
    with pytest.raises(Exception, match="cofferdam:"):
        check_incoming_mail(_imap())


def test_allowed_host_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, _DEV_INCOMING_ALLOWED)
    check_incoming_mail(_imap())  # must not raise


def test_other_host_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, _DEV_INCOMING_ALLOWED)
    with pytest.raises(Exception, match="cofferdam:"):
        check_incoming_mail(_imap("outlook.office365.com"))


def test_production_passes_through(monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, _PRODUCTION)
    check_incoming_mail(_imap("outlook.office365.com"))  # must not raise


def test_frappe_mail_host_is_its_site() -> None:
    account = _Account(name="FM", service="Frappe Mail", frappe_mail_site="https://mail.example.com")
    assert incoming_host(account) == "mail.example.com"
