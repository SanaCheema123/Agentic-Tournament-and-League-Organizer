"""Player messages in English or Urdu, with links that open WhatsApp or e-mail ready to send."""
import os
import re
import smtplib
import urllib.parse
from email.message import EmailMessage

from .schedule import parse

DAYS = {"en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
        "ur": ("پیر", "منگل", "بدھ", "جمعرات", "جمعہ", "ہفتہ", "اتوار")}
REASONS = {
    "rain": ("rain", "بارش"),
    "court": ("a court closure", "کورٹ بند ہونے"),
    "absence": ("a player being unavailable", "کسی کھلاڑی کی عدم دستیابی"),
    "no_show": ("a missed match", "پچھلی بار نہ کھیلے جانے"),
    "new": ("the new schedule", "نئے شیڈول"),
    "manual": ("a change by the organiser", "منتظم کی تبدیلی"),
}

TEXT = {
    "moved": ("Hi {name}, your {event} match against {opponent} has moved to {when} on {court}, because of {reason}. "
              "Please reply if this time does not work for you.",
              "السلام علیکم {name}، {event} میں {opponent} کے خلاف آپ کا میچ {reason} کی وجہ سے اب {when} کو {court} پر ہوگا۔ "
              "اگر یہ وقت آپ کے لیے مناسب نہیں تو براہ کرم جواب دیں۔"),
    "pending": ("Hi {name}, your {event} match against {opponent} could not take place as planned, because of {reason}. "
                "We are finding a new time and will message you soon.",
                "السلام علیکم {name}، {event} میں {opponent} کے خلاف آپ کا میچ {reason} کی وجہ سے طے شدہ وقت پر نہیں ہو سکا۔ "
                "ہم نیا وقت تلاش کر رہے ہیں اور جلد آپ کو پیغام بھیجیں گے۔"),
    "first": ("Hi {name}, you are in {event}. Your first match is against {opponent} on {when} on {court}. Good luck!",
              "السلام علیکم {name}، آپ {event} میں شامل ہیں۔ آپ کا پہلا میچ {opponent} کے خلاف {when} کو {court} پر ہے۔ نیک خواہشات!"),
    "next": ("Hi {name}, your next {event} match is against {opponent} on {when} on {court}.",
             "السلام علیکم {name}، {event} میں آپ کا اگلا میچ {opponent} کے خلاف {when} کو {court} پر ہے۔"),
    "walkover_win": ("Hi {name}, your {event} match against {opponent} is recorded as a walkover win for you.",
                     "السلام علیکم {name}، {event} میں {opponent} کے خلاف میچ آپ کی واک اوور جیت کے طور پر درج کر لیا گیا ہے۔"),
    "walkover_loss": ("Hi {name}, you did not come to your {event} match against {opponent}, so it is recorded as a walkover. "
                      "Please tell the organiser if something went wrong.",
                      "السلام علیکم {name}، آپ {event} میں {opponent} کے خلاف میچ کے لیے نہیں آئے، اس لیے یہ واک اوور درج ہوا ہے۔ "
                      "اگر کوئی مسئلہ تھا تو براہ کرم منتظم کو بتائیں۔"),
}


def when(start, language):
    moment = parse(start)
    day = DAYS[language][moment.weekday()]
    if language == "ur":
        return f"{day} {moment.day}/{moment.month}، {moment:%H:%M} بجے"
    return f"{day} {moment.day} {moment:%B} at {moment:%H:%M}"


def write(kind, player, opponent, event, start=None, court=None, reason="manual"):
    language = player.get("language") if player.get("language") in ("en", "ur") else "en"
    index = 1 if language == "ur" else 0
    text = TEXT[kind][index].format(
        name=player["name"].split()[0], opponent=opponent or ("ابھی طے نہیں" if index else "an opponent still to be decided"),
        event=event, when=when(start, language) if start else "", court=court or "",
        reason=REASONS.get(reason, REASONS["manual"])[index])
    return dict(player_id=player["id"], text=text, language=language)


def whatsapp_link(phone, text):
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("0") and len(digits) == 11:          # Pakistani mobile written as 03xx
        digits = "92" + digits[1:]
    return f"https://wa.me/{digits}?text={urllib.parse.quote(text)}" if len(digits) >= 10 else None


def email_link(address, subject, text):
    if not address or "@" not in address:
        return None
    return f"mailto:{address}?subject={urllib.parse.quote(subject)}&body={urllib.parse.quote(text)}"


def email_ready():
    return all(os.environ.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD"))


def send_email(address, subject, text):
    """Sends through the club's own mail account, for example Gmail with an app password."""
    message = EmailMessage()
    message["From"] = os.environ.get("SMTP_FROM") or os.environ["SMTP_USER"]
    message["To"] = address
    message["Subject"] = subject
    message.set_content(text)
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587")), timeout=30) as server:
        server.starttls()
        server.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        server.send_message(message)
