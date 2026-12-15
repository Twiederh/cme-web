#!/bin/sh
# Zweites Asterisk aus demselben Image, mit eigener Konfiguration und demselben Satz Module
cp /opt/cme-anlage/modules.conf /etc/asterisk/modules.conf
printf 'load => res_pjsip_registrar.so\nload => app_echo.so\nload => app_senddtmf.so\n' >> /etc/asterisk/modules.conf
for f in pjsip extensions manager; do sed "s|@KENNWORT@|$AMI_SECRET|g" "/amt/$f.conf" > "/etc/asterisk/$f.conf"; done
# 4 s festes A-law-Byte, so erkennt das Test-Telefon die Ansage (TON_AMT in szenarien.py)
python3 -c 'open("/tmp/ton.alaw", "wb").write(bytes([0x77]) * 32000)'
exec asterisk -f -vv
