"""Build and send the emails.

Settings come from .env (never from the code):
    SMTP_HOST=smtp.gmail.com   SMTP_PORT=465
    SMTP_USER=you@gmail.com    SMTP_PASSWORD=<16-letter Gmail app password>
    EMAIL_FROM=you@gmail.com   EMAIL_TO=a@x.org,b@y.org

If they are missing, or with --dry-run, the email is saved as a .eml file
in outputs/emails/ instead of being sent (open it with any mail program).
"""

from __future__ import annotations

import html
import logging
import mimetypes
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path

import pandas as pd

from . import config
from .mapping import ALERT_HEX, _alert, _fmt

log = logging.getLogger(__name__)


def smtp_settings() -> dict:
    return {
        "host": os.getenv("SMTP_HOST", "smtp.gmail.com"),
        "port": int(os.getenv("SMTP_PORT", "465")),
        "user": os.getenv("SMTP_USER"),
        "password": os.getenv("SMTP_PASSWORD"),
        "sender": os.getenv("EMAIL_FROM") or os.getenv("SMTP_USER"),
        "to": [a.strip() for a in os.getenv("EMAIL_TO", "").split(",") if a.strip()],
    }


def is_configured(s: dict | None = None) -> bool:
    s = s or smtp_settings()
    return bool(s["user"] and s["password"] and s["to"])


# ---------------------------------------------------------------------------
# HTML pieces (inline CSS: email programs ignore <style> blocks)
# ---------------------------------------------------------------------------
def _badge(level) -> str:
    a = _alert(level)
    return (f'<span style="background:{ALERT_HEX[a]};color:#fff;padding:2px 8px;'
            f'border-radius:10px;font-size:12px;font-weight:bold">{(a or "n/a").upper()}</span>')


def events_table(df: pd.DataFrame) -> str:
    th = 'style="text-align:left;padding:6px 8px;background:#0d47a1;color:#fff;font-size:12px"'
    td = 'style="padding:6px 8px;border-bottom:1px solid #e0e0e0;font-size:12px;vertical-align:top"'
    head = "".join(f"<th {th}>{h}</th>" for h in
                   ["Type", "Alert", "Mag.", "Where", "Distance", "Start (UTC)", "People exposed", "Link"])
    rows = []
    for r in df.to_dict("records"):
        change = ""
        if isinstance(r.get("previous_alert"), str) and r.get("previous_alert") != r.get("alert_level"):
            change = f'<br><span style="color:#777">was {html.escape(r["previous_alert"])}</span>'
        link = (f'<a href="{html.escape(str(r["url"]))}">event page</a>'
                if isinstance(r.get("url"), str) else "")
        rows.append(
            f"<tr><td {td}><b>{_fmt(r.get('event_type'))}</b><br>"
            f"<span style='color:#666'>{_fmt(r.get('source'))}</span></td>"
            f"<td {td}>{_badge(r.get('alert_level'))}{change}</td>"
            f"<td {td}>{_fmt(r.get('magnitude'))}</td>"
            f"<td {td}>{_fmt(r.get('countries'))}<br><span style='color:#666'>{_fmt(r.get('name'))}</span></td>"
            f"<td {td}>{_fmt(r.get('distance_km'), 0)} km</td>"
            f"<td {td}>{str(r.get('start_time'))[:16].replace('T', ' ')}</td>"
            f"<td {td}>{_fmt(r.get('population_exposed'), 0)}</td>"
            f"<td {td}>{link}</td></tr>")
    return (f'<table style="border-collapse:collapse;width:100%;font-family:Arial">'
            f"<tr>{head}</tr>{''.join(rows)}</table>")


def _page(heading: str, intro: str, table: str, cid: str | None, footer: str) -> str:
    img = (f'<img src="cid:{cid[1:-1]}" alt="Map" style="max-width:100%;border:1px solid #ddd;'
           f'border-radius:6px">' if cid else "")
    return f"""<html><body style="font-family:Arial;color:#222;max-width:860px">
<div style="background:#0d47a1;color:#fff;padding:14px 18px;border-radius:8px 8px 0 0">
  <div style="font-size:20px;font-weight:bold">{html.escape(heading)}</div>
  <div style="font-size:13px;opacity:.9">Hazard alerts · Kigali emergency response</div>
</div>
<div style="padding:14px 4px">
<p style="font-size:14px">{intro}</p>
{img}
<p style="font-size:13px;color:#555">👉 Open the attached <b>hazard_map.html</b> in a web browser for
the interactive map (zoom, layers, pop-ups, distance tool).</p>
{table}
<p style="font-size:11px;color:#888;margin-top:18px">{footer}</p>
</div></body></html>"""


def _text(df: pd.DataFrame, heading: str) -> str:
    lines = [heading, ""]
    for r in df.to_dict("records"):
        lines.append(f"- {r.get('event_type')} | {str(r.get('alert_level') or 'n/a').upper()} | "
                     f"M {r.get('magnitude')} | {r.get('countries')} | "
                     f"{r.get('distance_km')} km from Kigali | {r.get('start_time')} | {r.get('url')}")
    lines += ["", "Open the attached hazard_map.html for the interactive map."]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------
def build_message(subject: str, html_body: str, text_body: str, cid: str | None,
                  png: Path | None, attachments: list[Path]) -> EmailMessage:
    s = smtp_settings()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = s["sender"] or "hazard-alerts@localhost"
    msg["To"] = ", ".join(s["to"]) or "undisclosed-recipients:;"
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")
    if cid and png and Path(png).exists():
        msg.get_payload()[1].add_related(Path(png).read_bytes(), maintype="image",
                                         subtype="png", cid=cid)
    for p in attachments:
        p = Path(p)
        if not p.exists():
            continue
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        maintype, subtype = ctype.split("/", 1)
        msg.add_attachment(p.read_bytes(), maintype=maintype, subtype=subtype, filename=p.name)
    return msg


def alert_message(alerts: pd.DataFrame, generated_at: str, png=None, attachments=()):
    n = len(alerts)
    worst = "RED" if (alerts["alert_level"] == "red").any() else (
        "ORANGE" if (alerts["alert_level"] == "orange").any() else "")
    big = alerts.loc[alerts["magnitude"].notna(), "magnitude"]
    subject = (f"[Hazard alert{' ' + worst if worst else ''}] {n} new event"
               f"{'s' if n > 1 else ''} near Rwanda"
               + (f" (max M{big.max():.1f})" if not big.empty else ""))
    cid = make_msgid(domain="hazard-alerts") if png else None
    intro = (f"<b>{n}</b> new or upgraded event{'s' if n > 1 else ''} need attention: "
             f"orange/red alerts in Africa or within {int(config.RADIUS_KM):,} km of Kigali, or "
             f"earthquakes of magnitude {config.QUAKE_ALERT_MAG} or more within "
             f"{int(config.RADIUS_KM):,} km.")
    body = _page("⚠ New natural hazard alert", intro, events_table(alerts), cid,
                 f"Generated {generated_at} UTC from GDACS and USGS feeds. Automatic message.")
    return build_message(subject, body, _text(alerts, subject), cid, png, list(attachments))


def summary_message(week: pd.DataFrame, generated_at: str, png=None, attachments=()):
    subject = f"[Hazard alerts] Weekly summary: {len(week)} events near Rwanda"
    cid = make_msgid(domain="hazard-alerts") if png else None
    counts = week["event_type"].value_counts()
    parts = ", ".join(f"{v} {k.lower()}{'s' if v > 1 else ''}" for k, v in counts.items())
    intro = (f"No new orange/red event and no earthquake ≥ M{config.QUAKE_ALERT_MAG} near Kigali "
             f"triggered an alert since the last email. In the past {config.WEEKLY_SUMMARY_DAYS} days "
             f"the system recorded <b>{len(week)}</b> events: {parts or 'none'}.")
    table = events_table(week.head(25)) if len(week) else ""
    body = _page("Weekly hazard summary", intro, table, cid,
                 f"Generated {generated_at} UTC from GDACS and USGS feeds. Automatic message.")
    return build_message(subject, body, _text(week, subject), cid, png, list(attachments))


def send(msg: EmailMessage, dry_run: bool = False) -> str:
    """Send the message, or save it as .eml. Returns 'sent' or the file path."""
    s = smtp_settings()
    if dry_run or not is_configured(s):
        config.ensure_dirs()
        safe = "".join(ch if ch.isalnum() else "_" for ch in msg["Subject"])[:60]
        stamp = pd.Timestamp.now(tz="UTC").strftime("%Y%m%dT%H%M%S")
        path = config.EMAIL_DIR / f"{stamp}_{safe}.eml"
        path.write_bytes(bytes(msg))
        log.info("Email not sent (%s); saved to %s",
                 "dry run" if dry_run else "SMTP settings missing in .env", path)
        return str(path)
    ctx = ssl.create_default_context()
    if s["port"] == 465:
        with smtplib.SMTP_SSL(s["host"], s["port"], context=ctx, timeout=60) as srv:
            srv.login(s["user"], s["password"])
            srv.send_message(msg)
    else:                                  # 587 with STARTTLS
        with smtplib.SMTP(s["host"], s["port"], timeout=60) as srv:
            srv.starttls(context=ctx)
            srv.login(s["user"], s["password"])
            srv.send_message(msg)
    log.info("Email sent to %s", ", ".join(s["to"]))
    return "sent"
