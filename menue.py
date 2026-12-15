"""Gemeinsamer Kern der Ansagemenüs (Sprachmenüs): Prüfen, Wählplan-Kontexte [ivr-<id>], Sprachausgabe.

Wird von vmapps.py (mit CME) und anlage_asterisk.py (ohne CME) benutzt. Die Unterschiede je
Betriebsart kommen als Parameter: erlaubte Ziele und der Wählplan je Aktion.
"""
from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Callable, Sequence

RE_NAME = re.compile(r"^[A-Za-z0-9 äöüÄÖÜß_.,()/+\-]{1,40}$")
TASTEN = [*"1234567890", "*", "#"]
# Stimmen fuer die Sprachausgabe (Piper, laeuft lokal; Modelle werden beim ersten Gebrauch geladen)
STIMMEN = {
    "de_DE-thorsten-medium": "Thorsten (männlich)",
    "de_DE-thorsten-high": "Thorsten (männlich, beste Qualität, langsamer)",
    "de_DE-kerstin-low": "Kerstin (weiblich)",
    "de_DE-ramona-low": "Ramona (weiblich)",
    "de_DE-eva_k-x_low": "Eva (weiblich, einfach)",
}


class MenueFehler(ValueError):
    pass


def pruefen(body: dict, menues: list[dict], eigenes: dict | None,
            ziele: dict[str, tuple[Callable[[str], bool], str]],
            nummer_frei: Callable[[str], None], nummer_pflicht: bool = False) -> dict:
    """Eingabe eines Menüs prüfen. Ergebnis ohne `id`. `ziele`: Aktion -> (gültig?, Fehlertext)."""
    name = str(body.get("name") or "").strip()
    if not RE_NAME.match(name):
        raise MenueFehler("Name fehlt oder enthaelt unzulaessige Zeichen.")
    number = str(body.get("number") or "").strip()
    if number:
        nummer_frei(number)
    elif nummer_pflicht:
        raise MenueFehler("Rufnummer fuer das Menue fehlt.")
    try:
        timeout, repeats = int(body.get("timeout") or 5), int(body.get("repeats") or 2)
    except (TypeError, ValueError):     # TypeError: Liste oder Objekt statt Zahl
        raise MenueFehler("Wartezeit und Wiederholungen muessen Zahlen sein.") from None
    if not 1 <= timeout <= 30 or not 1 <= repeats <= 5:
        raise MenueFehler("Wartezeit 1-30 s, Wiederholungen 1-5.")
    ivr_ids = {i["id"] for i in menues}
    erlaubt = {*ziele, "ivr", "repeat", "hangup"}

    def act(a, where: str, allow_repeat: bool = True) -> dict:
        a = a or {}
        kind, target = str(a.get("action") or ""), str(a.get("target") or "").strip()
        if not kind:
            return {}
        if kind not in erlaubt or (kind == "repeat" and not allow_repeat):
            raise MenueFehler(f"{where}: ungueltige Aktion.")
        if kind == "ivr":
            # nur ASCII-Ziffern, gespeichert ohne führende Null: sonst Goto(ivr-01) ins Leere und Bezüge unerkannt
            if not (target.isascii() and target.isdigit()) or int(target) not in ivr_ids:
                raise MenueFehler(f"{where}: Untermenue auswaehlen.")
            target = str(int(target))
            if eigenes and int(target) == eigenes["id"]:
                raise MenueFehler(f"{where}: Fuer dasselbe Menue \"wiederholen\" nehmen.")
        elif kind in ziele:
            gueltig, text = ziele[kind]
            if not gueltig(target):
                raise MenueFehler(f"{where}: {text}")
        else:
            target = ""
        return {"action": kind, "target": target}

    keys = {}
    for k in TASTEN:
        a = act((body.get("keys") or {}).get(k), f"Taste {k}")
        if a:
            keys[k] = a
    return {"name": name, "number": number, "timeout": timeout, "repeats": repeats,
            "direct": bool(body.get("direct")), "keys": keys,
            "on_timeout": act(body.get("on_timeout"), "Keine Eingabe", False) or {"action": "hangup"},
            "on_invalid": act(body.get("on_invalid"), "Falsche Eingabe", False) or {"action": "hangup"}}


def ivr_ziele(m: dict) -> set[str]:
    """IDs (als Text) der Untermenüs, auf die das Menü zeigt (Tasten, keine/falsche Eingabe)."""
    return {str(a.get("target")) for a in [*m["keys"].values(), m.get("on_timeout") or {}, m.get("on_invalid") or {}]
            if a.get("action") == "ivr"}


def kontexte(menues: list[dict], durchwahl: list[str], aktion: Callable[[dict], list[str]],
             ansage: Callable[[dict], str], vorspann: Sequence[str] = ()) -> list[str]:
    """Wählplan-Zeilen: je Menü ein Kontext [ivr-<id>]. `aktion` liefert die Befehle je Aktion."""
    out: list[str] = []
    for ivr in menues:
        out += ["", f"; {ivr['name']}", f"[ivr-{ivr['id']}]",
                "exten => s,1,Answer()",
                *[f" same => n,{v}" for v in vorspann],
                " same => n,Wait(0.5)",
                f" same => n,Set(TIMEOUT(digit)={2 if ivr.get('direct') else 1})",
                " same => n,Set(IVR_TRY=0)",
                f" same => n(menu),Background({ansage(ivr)})",
                f" same => n,WaitExten({int(ivr.get('timeout', 5))})"]
        for key, a in ivr["keys"].items():
            if a.get("action"):
                lines = aktion(a)
                out.append(f"exten => {key},1,{lines[0]}")
                out += [f" same => n,{l}" for l in lines[1:]]
        if ivr.get("direct"):
            # Durchwahl: nur die internen Rufnummern, keine beliebigen Ziele
            for num in durchwahl:
                if num not in ivr["keys"] or not ivr["keys"][num].get("action"):
                    lines = aktion({"action": "dial", "target": num})
                    out.append(f"exten => {num},1,{lines[0]}")
                    out += [f" same => n,{l}" for l in lines[1:]]
        repeats = int(ivr.get("repeats", 2))
        for ex, act, pre in (("t", ivr.get("on_timeout") or {}, None),
                             ("i", ivr.get("on_invalid") or {}, "Playback(invalid)")):
            out.append(f"exten => {ex},1,Set(IVR_TRY=$[${{IVR_TRY}} + 1])")
            if pre:
                out.append(f" same => n,{pre}")
            out.append(f" same => n,GotoIf($[${{IVR_TRY}} < {repeats}]?s,menu)")
            out += [f" same => n,{l}" for l in aktion(act)]
    return out


def _stille_wav() -> bytes:
    """1 s Stille, 16 bit mono 22050 Hz (Ersatz für die Sprachausgabe in Tests)."""
    rate, n = 22050, 22050
    daten = b"\x00\x00" * n
    return (b"RIFF" + struct.pack("<I", 36 + len(daten)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
            + b"data" + struct.pack("<I", len(daten)) + daten)


class Sprache:
    """Sprachausgabe mit Piper; Stimmen liegen im Ordner `stimmen`."""

    def __init__(self, stimmen: Path):
        self.stimmen = stimmen
        self._lock = threading.Lock()
        self._cache: dict = {}

    @staticmethod
    def _ersatz() -> bool:
        return os.environ.get("MENUE_SPRACHE_ERSATZ") == "1"

    def _verfuegbar(self) -> bool:
        if self._ersatz():
            return True
        try:
            import piper  # noqa: F401
            return True
        except ImportError:
            return False

    def info(self) -> dict:
        voices = [{"id": v, "label": label, "installed": (self.stimmen / f"{v}.onnx").exists()}
                  for v, label in STIMMEN.items()]
        return {"available": self._verfuegbar(), "voices": voices}

    def eingabe(self, body: dict) -> tuple[str, str, float]:
        text = " ".join(str(body.get("text") or "").split())
        if not text:
            raise MenueFehler("Text fehlt.")
        if len(text) > 1500:
            raise MenueFehler("Höchstens 1500 Zeichen.")
        voice = str(body.get("voice") or "de_DE-thorsten-medium")
        if voice not in STIMMEN:
            raise MenueFehler("Unbekannte Stimme.")
        try:
            speed = float(body.get("speed") or 1.0)
        except ValueError:
            raise MenueFehler("Ungültiges Tempo.")
        if not 0.7 <= speed <= 1.4:
            raise MenueFehler("Tempo zwischen 0,7 und 1,4.")
        return text, voice, round(speed, 2)

    def fuer_telefon(self, raw: bytes) -> bytes:
        """Beliebige Audiodatei -> WAV 8 kHz mono 16 bit (fuer Asterisk), Lautstaerke angeglichen."""
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise MenueFehler("ffmpeg fehlt auf dem Server.")
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "in", Path(tmp) / "out.wav"
            src.write_bytes(raw)
            r = subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(src), "-t", "300", "-ac", "1", "-ar", "8000",
                                "-c:a", "pcm_s16le", "-af", "loudnorm=I=-18:TP=-2", str(dst)],
                               capture_output=True, timeout=120)
            if r.returncode != 0 or not dst.exists():
                raise MenueFehler("Die Datei konnte nicht umgewandelt werden: " +
                                  r.stderr.decode(errors="replace")[-300:])
            return dst.read_bytes()

    def vorlesen(self, text: str, voice: str, speed: float) -> bytes:
        """Text mit Piper vorlesen; die Stimme wird beim ersten Mal heruntergeladen (60-110 MB)."""
        if self._ersatz():
            return _stille_wav()
        try:
            import wave
            from piper import PiperVoice, SynthesisConfig
            from piper.download_voices import download_voice
        except ImportError:
            raise MenueFehler("Die Sprachausgabe (piper-tts) ist auf dem Server nicht installiert.")
        tts_dir = self.stimmen
        with self._lock:
            model = tts_dir / f"{voice}.onnx"
            if not model.exists() or not model.with_suffix(".onnx.json").exists():
                tts_dir.mkdir(parents=True, exist_ok=True)
                part = Path(tempfile.mkdtemp(dir=tts_dir, prefix=".dl-"))
                try:
                    download_voice(voice, part)
                    for f in part.iterdir():
                        f.replace(tts_dir / f.name)
                except Exception as e:
                    raise MenueFehler(f"Die Stimme konnte nicht geladen werden: {type(e).__name__}: {e}")
                finally:
                    shutil.rmtree(part, ignore_errors=True)
            if voice not in self._cache:
                self._cache.clear()      # nur eine Stimme im Speicher halten
                self._cache[voice] = PiperVoice.load(str(model))
            pv = self._cache[voice]
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "tts.wav"
                with wave.open(str(out), "wb") as w:
                    pv.synthesize_wav(text, w, syn_config=SynthesisConfig(length_scale=1.0 / speed))
                return out.read_bytes()
