"""Frappe webhook delivery interception.

Frappe sends a webhook first and inserts its Webhook Request Log afterwards
(``frappe.integrations.doctype.webhook.webhook.enqueue_webhook``), so the log
hook alone cannot stop a delivery. The policy is therefore checked before the
request is made, on both delivery paths:

* background delivery: the ``before_job`` hook checks every ``enqueue_webhook`` job;
* synchronous delivery: ``Webhook.execute_for_doc`` (see ``overrides.py``).

The Webhook Request Log hook stays as a second line (BR-DECISION-003..010).

Fails closed: missing policy or unknown integration → delivery blocked (ADR-0005).
Production environment → passes through without modification.

Convention: the policy file must contain an [integrations.frappe_webhooks] section
with kind = "webhook" to permit any webhook delivery in non-production environments.
Example:

    [integrations.frappe_webhooks]
    kind = "webhook"
    enabled = true
    allowed_hosts = ["hooks.example.com"]
    allowed_methods = ["POST"]
    allowed_operations = ["deliver"]

Note: Frappe v16 sends the request before inserting "Webhook Request Log"
(verified 2026-11-16 in ``webhook.py``), hence the pre-send checks.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

import frappe
from cofferdam.models import Environment

from cofferdam_app.policy import get_policy, site_policy_path

_log = logging.getLogger("cofferdam_app")

_INTEGRATION = "frappe_webhooks"
_KIND = "webhook"
_OPERATION = "deliver"
_METHOD = "POST"
_ENQUEUE_WEBHOOK = "frappe.integrations.doctype.webhook.webhook.enqueue_webhook"


def _enforce(url: str, method: str = _METHOD) -> None:
    """Throw unless the site policy permits a webhook delivery to *url*."""
    site: str = frappe.local.site
    policy = get_policy(site)

    if policy is None:
        frappe.throw(
            f"cofferdam: No policy file found. "
            f"Create {site_policy_path(site)} to configure webhook delivery for this environment."
        )
        return  # frappe.throw() always raises; satisfies mypy's narrowing

    # Production: pass through without modification.
    if policy.environment is Environment.PRODUCTION:
        return

    # Extract hostname from the delivery URL for host-level policy check.
    host: str = urlparse(url).hostname or ""

    decision = policy.decide(
        integration=_INTEGRATION,
        kind=_KIND,
        operation=_OPERATION,
        method=method,
        host=host,
    )

    if not decision.allowed:
        _log.warning(
            "cofferdam: webhook to %r blocked (env=%s, integration=%s, reason=%s)",
            url,
            policy.environment.value,
            _INTEGRATION,
            decision.reason_code,
        )
        frappe.throw(
            f"cofferdam: Webhook delivery to {url!r} blocked "
            f"(env={policy.environment.value}, reason={decision.reason_code}). "
            "Add [integrations.frappe_webhooks] with the target host to "
            "environment_policy.toml to permit delivery."
        )


def before_insert_webhook_request_log(doc: Any, method: Any = None) -> None:
    """Intercept Webhook Request Log before insert and apply cofferdam policy.

    Wired via hooks.py doc_events. Uses the standard decision engine
    (BR-DECISION-003..010) with integration name "frappe_webhooks".
    """
    _enforce(doc.url or "")


def webhook_request_url(doc: Any, webhook: Any) -> str:
    """Return the URL Frappe would deliver *webhook* for *doc* to."""
    if webhook.get("is_dynamic_url"):
        from frappe.integrations.doctype.webhook.webhook import get_context

        return str(frappe.render_template(webhook.get("request_url") or "", get_context(doc)))
    return webhook.get("request_url") or ""


def check_webhook_delivery(doc: Any, webhook: Any) -> None:
    """Throw unless *webhook* may be delivered for *doc*; called before the request.

    *webhook* may be the Webhook document or the cached row Frappe enqueues, which
    carries only the name; the document is loaded as ``enqueue_webhook`` does.
    A URL that cannot be rendered is blocked (fail closed).
    """
    if webhook.get("request_url") is None and webhook.get("name"):
        webhook = frappe.get_doc("Webhook", webhook.get("name"))
    try:
        url = webhook_request_url(doc, webhook)
    except Exception as exc:
        _log.warning("cofferdam: webhook URL could not be rendered: %s", exc)
        url = ""
    _enforce(url, (webhook.get("request_method") or _METHOD).upper())


def before_job(method: str | None = None, kwargs: dict[str, Any] | None = None, **_: Any) -> None:
    """``before_job`` hook: check background webhook deliveries before they run."""
    if method != _ENQUEUE_WEBHOOK:
        return
    kwargs = kwargs or {}
    check_webhook_delivery(kwargs.get("doc"), kwargs.get("webhook") or {})
