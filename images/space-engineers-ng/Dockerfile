# Space Engineers Dedicated Server fuer das Nexus-Panel (Template space_engineers).
#
# Debian 13 + Proton-Wine 11 (Valves Wine-Zweig, eigenstaendiger Build von Kron4ek)
# mit fsync: Thread-Synchronisation ueber Futexe im Kernel statt ueber den
# einzelnen wineserver-Prozess — das ist der Leistungsgewinn gegenueber der
# Wine-9-Variante (Template space_engineers_wine).
#
# Das Image liegt in keiner Registry. Gebaut wird es je Node einmal mit
#   ./install.sh images
# Der Tag steht in der naechsten Zeile und muss zum Template passen
# (backend/tests/test_se_templates.py prueft das):
# nexus-image: nexus/space-engineers-ng:1.0
#
# Neue Wine-Version: WINE_URL und WINE_SHA256 aendern (Quelle: Kron4ek/Wine-Builds,
# Datei wine-proton-*-amd64-wow64.tar.xz), Tag hier und im Template erhoehen.

# Quelle des fertigen Wine-Prefix (.NET Framework 4.8 + VC-Runtime). Per Digest
# festgenagelt; nur das Prefix wird uebernommen, Wine 9 und Debian 12 nicht.
FROM devidian/spaceengineers@sha256:15bd1fff0d524dbfbb6cfd50c9d64deec57e778d9bf86598275f28427bfaa7a9 AS prefix

FROM debian:13-slim
ARG WINE_URL=https://github.com/Kron4ek/Wine-Builds/releases/download/proton-11.0-3/wine-proton-11.0-3-amd64-wow64.tar.xz
ARG WINE_SHA256=152cfcbc7b5e97ab40bfb648aecb8f874fd4a17246b6491c77fe8295374c9718
ARG DEBIAN_FRONTEND=noninteractive

# lib32gcc-s1: SteamCMD ist ein 32-Bit-Programm. Der Rest sind die Bibliotheken,
# die Wine ohne Bildschirm tatsaechlich laedt (wow64-Build: nur 64 Bit noetig).
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends \
      ca-certificates curl xz-utils lib32gcc-s1 \
      libfreetype6 libfontconfig1 libgnutls30t64 libunwind8 libkrb5-3 libgssapi-krb5-2 \
 && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL -o /tmp/wine.tar.xz "$WINE_URL" \
 && echo "$WINE_SHA256  /tmp/wine.tar.xz" | sha256sum -c - \
 && mkdir /opt/wine && tar -xJf /tmp/wine.tar.xz -C /opt/wine --strip-components=1 && rm /tmp/wine.tar.xz

# SteamCMD direkt von Valve; gleicher Aufrufpfad wie im Wine-9-Image, damit
# beide Varianten dasselbe Startscript nutzen.
RUN mkdir -p /opt/steamcmd /usr/games \
 && curl -fsSL https://steamcdn-a.akamaihd.net/client/installer/steamcmd_linux.tar.gz | tar -xz -C /opt/steamcmd \
 && printf '#!/bin/sh\nexec /opt/steamcmd/steamcmd.sh "$@"\n' > /usr/games/steamcmd && chmod +x /usr/games/steamcmd \
 && /usr/games/steamcmd +quit

COPY --from=prefix /root/server /root/server

# PROTON_DISABLE_LSTEAMCLIENT: Proton leitet steamclient64.dll sonst auf seine
# eigene Bruecke zum Linux-Steam-Client um; der Dedicated Server bringt die
# Windows-DLL selbst mit und stuerzt mit der Umleitung beim Steam-Start ab.
ENV WINEPREFIX=/root/server WINEARCH=win64 WINEDEBUG=-all \
    PATH=/opt/wine/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    WINEFSYNC=1 PROTON_DISABLE_LSTEAMCLIENT=1

# Prefix einmal auf die neue Wine-Version heben, sonst passiert das bei jedem
# Container-Start. Der letzte Befehl bricht den Build ab, falls .NET 4.8 fehlt.
RUN wineboot -u && wineserver -w \
 && test -f /root/server/drive_c/windows/Microsoft.NET/Framework64/v4.0.30319/clr.dll

WORKDIR /root
