"""Sending mail from the candidate's Gmail to himself: the daily digest and the replies in its thread."""
import os
import smtplib
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path

MARK = "X-Career-Intel"      # header on everything the system sends, so it never answers itself
DOCX = ("application", "vnd.openxmlformats-officedocument.wordprocessingml.document")


def new_message_id() -> str:
    return make_msgid("career-intel", domain="career-intel.local")


def send(subject: str, body: str, message_id: str = "", reply_to_id: str = "", attachments: list[Path] = ()) -> None:
    user, pw, to = os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"], os.environ["DIGEST_TO"]
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, f"Career Intel <{user}>", to
    msg["Message-ID"] = message_id or new_message_id()
    msg[MARK] = "1"
    if reply_to_id:
        msg["In-Reply-To"] = msg["References"] = reply_to_id
    msg.set_content("This email needs an HTML view.")
    msg.add_alternative(body, subtype="html")
    for p in attachments:
        msg.add_attachment(p.read_bytes(), maintype=DOCX[0], subtype=DOCX[1], filename=p.name)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(user, pw)
        s.send_message(msg)
