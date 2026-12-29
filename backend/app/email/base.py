"""What the rest of the code knows about sending email (the adapter rule, intent §14).

A real provider would be added like this (not done: no account, no real sending):

1. A new class in its own module (e.g. app/email/<provider>.py) with the `send`
   method below, calling the provider's HTTPS API.
2. Its key as a SecretStr in app/config.py (never logged), passed to the class.
3. One new branch in get_email_sender() (app/email/outbox.py) for its
   EMAIL_PROVIDER value.

`send` raises when the email was not accepted: the alerts job then knows to try
again on its next run. It must not put the address or the key in its log.
"""

from typing import Protocol


class EmailSender(Protocol):
    async def send(self, to: str, subject: str, body: str) -> None: ...
