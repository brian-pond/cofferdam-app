"""DocType class overrides that check policy before Frappe connects out.

Wired via hooks.py ``override_doctype_class``. Kept apart from the policy
modules because importing Frappe's DocType classes needs a real bench.
"""

from __future__ import annotations

from typing import Any

from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.integrations.doctype.webhook.webhook import Webhook

from cofferdam_app.incoming_mail import check_incoming_mail
from cofferdam_app.webhooks import check_webhook_delivery


class CofferdamEmailAccount(EmailAccount):
    def get_incoming_server(self, *args: Any, **kwargs: Any) -> Any:
        check_incoming_mail(self)
        return super().get_incoming_server(*args, **kwargs)

    def receive(self, *args: Any, **kwargs: Any) -> Any:
        # Frappe Mail pulls through its API client, not get_incoming_server.
        if self.enable_incoming:
            check_incoming_mail(self)
        return super().receive(*args, **kwargs)


class CofferdamWebhook(Webhook):
    def execute_for_doc(self, doc: Any) -> None:
        check_webhook_delivery(doc, self)
        super().execute_for_doc(doc)
