"""Gemeinsamer Kern der Konferenzräume (Asterisk ConfBridge), mit und ohne CME.

Prüfung der Einstellungen, ConfBridge-Profile, Kontext [conf-<id>] und die
Auswertung von `confbridge list`. features.py (mit CME) und waehlplan.py
(ohne CME) benutzen ihn, die Ausgabe mit CME bleibt Zeichen für Zeichen gleich
(tests/daten/konferenz-cme-vorher.*).
"""
from __future__ import annotations

import re
from typing import Callable

RE_PIN = re.compile(r"^[0-9]{3,8}$")


class KonferenzFehler(ValueError):
    pass


def einstellungen(b: dict, musik: set[str]) -> dict:
    """PIN, Moderator-PIN, Höchstzahl, Wartemusik und Ansage aus einer Eingabe prüfen."""
    pin, mpin = str(b.get("pin") or "").strip(), str(b.get("mpin") or "").strip()
    for p, was in ((pin, "PIN"), (mpin, "Moderator-PIN")):
        if p and not RE_PIN.match(p):
            raise KonferenzFehler(f"{was}: 3–8 Ziffern.")
    if pin and pin == mpin:
        raise KonferenzFehler("PIN und Moderator-PIN müssen verschieden sein.")
    mx = str(b.get("max") or "").strip()
    if mx and (not mx.isdigit() or not 2 <= int(mx) <= 50):
        raise KonferenzFehler("Höchstens 2–50 Teilnehmer (oder leer lassen).")
    mus = str(b.get("music") or "")
    if mus and mus not in musik:
        raise KonferenzFehler("Unbekannte Wartemusik.")
    return {"pin": pin, "mpin": mpin, "max": int(mx) if mx else 0, "music": mus,
            "announce": bool(b.get("announce", True))}


def profile(r: dict, klasse: Callable[[str], str]) -> str:
    """ConfBridge-Profile (Brücke, Teilnehmer, Moderator) eines Raums."""
    i = r["id"]
    moh = ["music_on_hold_when_empty=yes", f"music_on_hold_class={klasse(r['music'])}"] if r.get("music") \
        else ["music_on_hold_when_empty=no"]
    ann = ["announce_user_count=yes", "announce_only_user=yes"] if r.get("announce", True) \
        else ["quiet=yes"]
    out = [f"; {r['name']}", f"[cme-{i}-bridge]", "type=bridge"]
    if r.get("max"):
        out.append(f"max_members={int(r['max'])}")
    out += ["", f"[cme-{i}-user]", "type=user", "dsp_drop_silence=yes", *moh, *ann]
    if r.get("mpin"):
        out += ["wait_marked=yes", "end_marked=yes"]
    out += ["", f"[cme-{i}-admin]", "type=user", "admin=yes", "marked=yes", "dsp_drop_silence=yes", *moh, *ann, ""]
    return "\n".join(out)


def kontext(r: dict) -> list[str]:
    """Zeilen des Kontexts [conf-<id>] (beginnt mit Leerzeile und Namen)."""
    i = r["id"]
    user = f"ConfBridge(cme-{i},cme-{i}-bridge,cme-{i}-user,cme-user-menu)"
    admin = f"ConfBridge(cme-{i},cme-{i}-bridge,cme-{i}-admin,cme-admin-menu)"
    out = ["", f"; {r['name']}", f"[conf-{i}]",
           "exten => s,1,Answer()",
           " same => n,Wait(0.5)"]
    if not r.get("pin") and not r.get("mpin"):
        return out + [f" same => n,{user}", " same => n,Hangup()"]
    out += [" same => n,Set(CTRY=0)",
            " same => n(pin),Read(CPIN,conf-getpin,8,,1,10)"]
    if r.get("mpin"):
        out.append(f' same => n,GotoIf($["${{CPIN}}" = "{r["mpin"]}"]?admin)')
    out.append(f' same => n,GotoIf($["${{CPIN}}" = "{r.get("pin", "")}"]?user)')
    return out + [" same => n,Set(CTRY=$[${CTRY} + 1])",
                  " same => n,Playback(conf-invalidpin)",
                  " same => n,GotoIf($[${CTRY} < 3]?pin)",
                  " same => n,Playback(vm-goodbye)",
                  " same => n,Hangup()",
                  f" same => n(user),{user}",
                  " same => n,Hangup()",
                  f" same => n(admin),{admin}",
                  " same => n,Hangup()"]


def teilnehmer(ausgabe: str) -> dict[str, int]:
    """Teilnehmer je Raum aus der Ausgabe von `confbridge list`."""
    res = {}
    for line in ausgabe.splitlines():
        m = re.match(r"^(cme-\d+)\s+(\d+)", line.strip())
        if m:
            res[m.group(1)] = int(m.group(2))
    return res
