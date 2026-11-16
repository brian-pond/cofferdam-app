"""Inbound email interception: Email Account pulls (IMAP, POP3 and Frappe Mail).

A restored database can hold Email Accounts with incoming mail enabled. Without
a guard, a non-production site would log in to those mailboxes, and could mark
messages read or delete them. The policy is checked before Frappe connects, in
``EmailAccount.receive`` (every pull, including Frappe Mail's API pull) and
``EmailAccount.get_incoming_server`` (IMAP/POP3, including the connection test
on save); see ``overrides.py``.

Fails closed: missing policy or unknown integration → pull blocked (ADR-0005).
Production environment → passes through without modification.

Convention: to permit pulls in a non-production environment, the policy file
must contain an [integrations.frappe_email_incoming] section with kind = "email":

    [integrations.frappe_email_incoming]
    kind = "email"
    enabled = true
    allowed_hosts = ["imap.example.com"]
    allowed_operations = ["receive"]
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

import frappe
from cofferdam.models import Environment

from cofferdam_app.policy import get_policy, site_policy_path

_log = logging.getLogger("cofferdam_app")

_INTEGRATION = "frappe_email_incoming"
_KIND = "email"
_OPERATION = "receive"


def incoming_host(email_account: Any) -> str:
    """Return the host the Email Account pulls from."""
    if email_account.get("service") == "Frappe Mail":
        site = email_account.get("frappe_mail_site") or ""
        return urlparse(site).hostname or site
    return email_account.get("email_server") or ""


def check_incoming_mail(email_account: Any) -> None:
    """Throw unless the site policy permits pulling mail for *email_account*."""
    site: str = frappe.local.site
    policy = get_policy(site)

    if policy is None:
        frappe.throw(
            f"cofferdam: No policy file found. "
            f"Create {site_policy_path(site)} to configure incoming email for this environment."
        )
        return  # frappe.throw() always raises; satisfies mypy's narrowing

    # Production: pass through without modification.
    if policy.environment is Environment.PRODUCTION:
        return

    host = incoming_host(email_account)
    account = email_account.get("name") or email_account.get("email_account_name")
    decision = policy.decide(
        integration=_INTEGRATION,
        kind=_KIND,
        operation=_OPERATION,
        host=host,
    )

    if not decision.allowed:
        _log.warning(
            "cofferdam: incoming mail for %r from %r blocked (env=%s, reason=%s)",
            account,
            host,
            policy.environment.value,
            decision.reason_code,
        )
        frappe.throw(
            f"cofferdam: Incoming mail for Email Account {account!r} "
            f"from {host!r} blocked (env={policy.environment.value}, "
            f"reason={decision.reason_code}). Add [integrations.frappe_email_incoming] "
            "with the mail host to environment_policy.toml to permit it."
        )
