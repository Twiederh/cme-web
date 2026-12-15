#!/bin/sh
# Zweites Asterisk aus demselben Image, mit eigener Konfiguration und demselben Satz Module
cp /opt/cme-anlage/modules.conf /etc/asterisk/modules.conf
printf 'load => res_pjsip_registrar.so\nload => app_echo.so\nload => app_senddtmf.so\n' >> /etc/asterisk/modules.conf
# Probelauf Spracherkennung (Ablauf M8): AEAP-Verbindung zum Dienst sprache
printf 'load => %s\n' res_http_websocket.so res_aeap.so res_speech.so res_speech_aeap.so app_speech_utils.so \
  >> /etc/asterisk/modules.conf
# Die Probe läuft in Kanälen aus AMI-Originate, dort sperrt Asterisk Set(DB(…)) ("Dangerous function"). Nur im Amt.
sed -i 's/^\[options\]$/[options]\nlive_dangerously = yes/' /etc/asterisk/asterisk.conf
# codecs=slin16: Asterisk schickt immer 16 kHz (der Codec heißt bei 8 und 16 kHz "slin", der Dienst sieht die Rate nicht)
printf '[sprache]\ntype=client\nurl=ws://%s\nprotocol=speech_to_text\ncodecs=slin16\n' "$SPRACHE" > /etc/asterisk/aeap.conf
for f in pjsip extensions manager; do sed "s|@KENNWORT@|$AMI_SECRET|g" "/amt/$f.conf" > "/etc/asterisk/$f.conf"; done
# 4 s festes A-law-Byte, so erkennt das Test-Telefon die Ansage (TON_AMT in szenarien.py)
python3 -c 'open("/tmp/ton.alaw", "wb").write(bytes([0x77]) * 32000)'
# Ablauf M8: 6 s lange Ansage, 3 s Stille nach einem gesprochenen Wort (sonst sieht die Erkennung kein Wortende)
python3 -c 'open("/tmp/ansage6.alaw", "wb").write(bytes([0x77]) * 48000); open("/tmp/stille.alaw", "wb").write(bytes([0xd5]) * 24000)'
exec asterisk -f -vv
