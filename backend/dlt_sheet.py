# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Write docs/SMS_SETUP.md: how to switch on real SMS, with every message ready
to paste into the DLT portal, straight from app/sms.py. The sheet is written on
the machine that needs it and, like other notes, is not kept in git.

    ../.venv/bin/python dlt_sheet.py
"""

from __future__ import annotations

from pathlib import Path

from app import sms

OUT = Path(__file__).resolve().parents[1] / "docs" / "SMS_SETUP.md"
LANGUAGE = {"en": "English", "hi": "Hindi", "mr": "Marathi"}

HEAD = """# Switching on real SMS

The app's SMS is built and tested in both directions, and until an account
exists it writes each text to a file (`SMS_BACKEND=outbox`). Sending to real
phones in India needs a registration that only an organisation's own authorised
person can make: it asks for their identity papers, a signed letter and a fee.
Everything that can be prepared beforehand is on this page. It is written by
`backend/dlt_sheet.py` from the messages in `backend/app/sms.py`; run that again
after changing one.

## Steps

1. **Register the organisation** (the "principal entity") on one operator's DLT
   portal: SmartPing, Airtel, Jio or Vi. Operators ask for PAN, GST, proof of
   identity and address, and an authorisation letter on letterhead when the
   person applying is not the owner. A college, society or department registers
   under its own name. MSG91's guides give about Rs 5,000 plus tax and two or
   three days; the portal's own page has the current figure.
2. **Apply for a header**, the six letters a farmer sees as the sender:
   `ANRKSK`. If it does not match the organisation's name the portal may ask for
   a letter saying that AnnRakshak is its service.
3. **Whitelist the link and the phone number** the messages carry, before the
   templates: the app's own https address (`ANNRAKSHAK_PUBLIC_URL`), and the
   Kisan Call Centre, 1800-180-1551. If MSG91 shortens links, whitelist its short
   domain as well: the portal checks the link that is actually sent.
4. **Add MSG91 as telemarketer** (Walkover Web Solutions Private Limited) and
   finish the chain it asks for; without it nothing is delivered. Take the
   telemarketer number from MSG91's own help page.
5. **Register the templates** below. Category: Service (some portals say Service
   Implicit or Service Inferred). Hindi and Marathi are registered as regional or
   Unicode text. English is required for every message; the other two are used
   where registered, and otherwise that farmer gets English.
6. **In MSG91**, make one Flow per template with the same words, naming the slots
   as in the last column.
7. **In `.env`** set `SMS_BACKEND=msg91`, `SMS_SENDER_ID`, `MSG91_AUTH_KEY`,
   `MSG91_DLT_TEMPLATES` (each template's Flow id under its name below), and
   `MSG91_DLR_SECRET` and `SMS_INBOUND_SECRET` (two long random words of your own).
   The server refuses to start in production while an English template is missing.
8. **Give MSG91 two addresses**: `https://<host>/api/sms/report/<MSG91_DLR_SECRET>`
   for delivery reports, and `https://<host>/api/sms/inbound/<SMS_INBOUND_SECRET>`
   for farmers' replies (1, 2, 3, STOP, START). Replies also need a number that can
   receive texts; without one the app asks the day-4 question with a link instead.

The slots carry a type because portals have refused the untyped `{#var#}` in new
templates since January 2026. A few portals use a shorter spelling of the same
types (Vi: `{#num#}`, `{#alp#}`, `{#urg#}`): use the one the portal shows. Rules
read on 25 December 2026 from
[Fast2SMS](https://www.fast2sms.com/help/dlt-template-format/),
[SMSGatewayCenter](https://www.smsgatewaycenter.com/blog/trai-dlt-mandatory-variable-tagging-sms-templates/) and
[MSG91](https://msg91.com/help/dlt-registration-in-india/dlt-faqs), which are
providers' guides and not the regulator's own text.

## Templates
"""


def sheet() -> str:
    out = [HEAD]
    for lang in sms.DLT_LANGS:
        out.append(f"\n### {LANGUAGE[lang]}\n\n| Name in `.env` | Paste this | Slots, in order |\n|---|---|---|\n")
        for name, (_, words) in sms.DLT.items():
            slots = ", ".join(sms.re.findall(r"{(\w+)}", words[lang])) or "none"
            out.append(f"| `{name}:{lang}` | {sms.dlt_wording(name, lang)} | {slots} |\n")
    return "".join(out)


if __name__ == "__main__":
    OUT.write_text(sheet(), encoding="utf-8")
    print(f"wrote {OUT}")
