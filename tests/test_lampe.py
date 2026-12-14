"""Nachrichtenanzeige an den Tischtelefonen (lampe.py). Start: tests/run.sh test_lampe"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from halten import Halten
from lampe import Lampe


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    """Asterisk-Attrappe: merkt sich die Aktionen"""
    def __init__(self):
        self.gesendet, self.da = [], True

    def action(self, name, **f):
        if name != "PJSIPNotify":
            return {}
        self.gesendet.append((f["URI"], f["Variable"]))
        return {"Response": "Success"} if self.da else {}

    def getvar(self, *_a):
        return ""

    def dbdeltree(self, _f):
        pass


ami = Ami()
zahlen = {"21": (2, 1), "30": (1, 4)}
telefone = {"LABgig": "21"}
mitglieder = {"21": ["21", "30"], "22": ["30"]}          # Nummer -> ihre Postfächer


def stand(box):
    if box == "kaputt":
        raise OSError("Platte")
    return zahlen.get(box, (0, 0))


def empfaenger(box):
    return ["21"] if box == "kaputt" else [n for n, b in mitglieder.items() if box in b]


l = Lampe(ami, lambda nr: [sum(x) for x in zip((0, 0), *(stand(b) for b in mitglieder.get(nr, [])))], lambda: telefone,
          empfaenger, "192.0.2.1")


def neu():
    out, ami.gesendet = ami.gesendet, []
    return out


def wartet(box):
    l.handle({"Event": "MessageWaiting", "Mailbox": f"{box}@default", "Waiting": "1"})


wartet("30")
g = neu()
check(len(g) == 1 and g[0][0] == "sip:21@192.0.2.1:5064", f"nur die Nummer mit Tischtelefon bekommt die Anzeige: {g}")
check(g[0][1] == "Event=message-summary,Content-type=application/simple-message-summary,Content=Messages-Waiting: yes,"
      "Content=Voice-Message: 3/5 (0/0)", f"Summe aus eigenem Postfach und Gruppe: {g[0][1]}")
wartet("21")
check(neu() == [], "unveränderter Stand geht nicht noch einmal hinaus")
l.handle({"Event": "Hangup", "Channel": "PJSIP/kamailio-1"})
check(neu() == [], "andere Ereignisse zählen nicht")
wartet("99")
check(neu() == [], "fremdes Postfach zählt nicht")

l.angemeldet("labgig")
check(len(neu()) == 1, "nach der Anmeldung des Telefons kommt der Stand erneut")
l.angemeldet("LABa")
check(neu() == [], "Anmeldung einer App löst nichts aus")

zahlen.update({"21": (0, 3), "30": (0, 4)})
wartet("30")
g = neu()
check(len(g) == 1 and "Messages-Waiting: no," in g[0][1] and "Voice-Message: 0/7 (0/0)" in g[0][1], f"keine neue Nachricht: {g}")

mitglieder["21"] = ["21"]
l.alle()
check(len(neu()) == 1, "geänderte Gruppe ändert die Summe")
l.alle()
check(neu() == [], "alle(): nur, was sich geändert hat")

ami.da = False
zahlen["21"] = (1, 3)
wartet("21")
neu()
ami.da = True
l.alle()
check(len(neu()) == 1, "nicht angekommen (keine Verbindung): beim nächsten Mal erneut")

# an Halten angeschlossen
h = Halten(ami, lambda *a, **k: None, "anlage.test", "192.0.2.1", auch=l)
zahlen["21"] = (2, 3)
h.handle({"Event": "MessageWaiting", "Mailbox": "21@default"})
check(len(neu()) == 1, "Halten reicht das Ereignis weiter")
mitglieder["21"] = ["kaputt"]
h.handle({"Event": "MessageWaiting", "Mailbox": "kaputt@default"})
l.alle()
l.angemeldet("LABgig")
check(neu() == [], "Fehler beim Lesen hält nichts auf")
mitglieder["21"] = ["21"]
zahlen["21"] = (5, 0)
h.verbunden()
check(len(neu()) == 1, "nach der Verbindung zu Asterisk wird der Stand nachgeholt")
print("ok")
