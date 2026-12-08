from typing import Protocol


class EmailSender(Protocol):
    def send_invitation(self, *, to_email: str, invitation_link: str, organization_name: str) -> None: ...


class ConsoleEmailSender:
    """Dev email backend: logs the invitation link (never a token hash)."""

    def send_invitation(self, *, to_email: str, invitation_link: str, organization_name: str) -> None:
        import logging

        logging.getLogger("inventory_os.emails").info(
            "invitation email to=%s organization=%s link=%s", to_email, organization_name, invitation_link
        )