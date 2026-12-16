"""Domain-Regeln: mit welchen fremden Domains über Adressen telefoniert werden darf.

Dokument `domains` = {"modus": "alle"|"nur"|"ausser", "liste": [...]}. cme-web hängt die Regel
als Zeilen an `sip-aliases` (`zeilen`), Kamailio entscheidet danach (route DOMAIN_PRUEFEN).
Einträge: `example.com` oder `*.example.com` (trifft nur Unterdomains)."""
import ipaddress
import re

MODI = ("alle", "nur", "ausser")
MAX_EINTRAEGE = 200
_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


def _labels(text: str) -> list[str]:
    """Labels in Kleinschreibung und Punycode; ValueError bei Unsinn."""
    out = []
    for l in text.split("."):
        l = l.lower()
        if l and not l.isascii():
            l = l.encode("idna").decode("ascii")
        if not _LABEL.match(l):
            raise ValueError
        out.append(l)
    return out


def normalisieren(eintrag: str) -> str:
    roh = (eintrag or "").strip()
    try:
        text = roh.lower().rstrip(".")
        stern = text.startswith("*.")
        if stern:
            text = text[2:]
        try:
            ipaddress.ip_address(text)
        except ValueError:
            pass
        else:
            raise ValueError
        labels = _labels(text)
        if len(labels) < 2:
            raise ValueError
    except (ValueError, UnicodeError):
        raise ValueError(f"Keine gültige Domain: {roh}") from None
    return ("*." if stern else "") + ".".join(labels)


def pruefen_regel(d: dict) -> dict:
    d = d or {}
    modus = d.get("modus", "alle")
    if modus not in MODI:
        raise ValueError(f"Unbekannter Modus: {modus}")
    liste = d.get("liste") or []
    if isinstance(liste, str):
        liste = [t for t in re.split(r"[,;\s]+", liste) if t]
    norm = sorted({normalisieren(e) for e in liste})
    if len(norm) > MAX_EINTRAEGE:
        raise ValueError(f"Höchstens {MAX_EINTRAEGE} Einträge")
    return {"modus": modus, "liste": norm}


def _treffer(liste: list[str], domain: str) -> str:
    """Der Eintrag, der die Domain trifft, sonst ''."""
    if domain in liste:
        return domain
    labels = domain.split(".")
    for i in range(1, len(labels) - 1):          # echte Suffixe mit mindestens zwei Labels
        muster = "*." + ".".join(labels[i:])
        if muster in liste:
            return muster
    return ""


def erlaubt(regel: dict, domain: str, eigene: list[str]) -> tuple[bool, str]:
    d = (domain or "").strip().lower().rstrip(".")
    if d in {(e or "").strip().lower().rstrip(".") for e in eigene}:
        return True, "eigene Domain"
    modus = (regel or {}).get("modus", "alle")
    if modus == "alle":
        return True, ""
    treffer = _treffer(regel.get("liste") or [], d)
    if modus == "ausser":
        return (False, f"gesperrt durch {treffer}") if treffer else (True, "")
    return (True, f"erlaubt durch {treffer}") if treffer else (False, "nicht in der Liste")


def zeilen(regel: dict) -> list[str]:
    modus = (regel or {}).get("modus", "alle")
    if modus not in ("nur", "ausser"):
        return []
    return [f"@m {modus}"] + [f"@x {e}" for e in regel.get("liste") or []]
