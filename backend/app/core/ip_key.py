"""Zähl- und Sperrschlüssel aus Client-Adressen (I7).

Ein IPv6-Anschluss bekommt üblicherweise ein ganzes /64 — 2^64 Adressen. Je
Adresse gezählt, hätte ein Angreifer damit unbegrenzt frische Schlüssel, und
Login-Sperre wie Rate-Limit liefen ins Leere. Deshalb zählt bei IPv6 das
/64-Netz. Nur für Schlüssel gedacht: angezeigt und protokolliert wird weiter
die echte Adresse.
"""

import ipaddress

IPV6_KEY_PREFIX = 64


def ip_key(address: str) -> str:
    """Schlüssel für Login-Sperre und Rate-Limit: IPv6 als /64-Netz, IPv4 unverändert.

    IPv4-gemappte Adressen (`::ffff:203.0.113.7`) zählen als ihre IPv4-Adresse —
    sonst teilten sich alle IPv4-Clients eines Dual-Stack-Sockets das Netz
    `::/64`. Was keine IP-Adresse ist (z. B. `unknown`), bleibt, wie es ist.
    """
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(ip, ipaddress.IPv4Address):
        return address
    if ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    # Über den Ganzzahlwert: eine Zonen-ID (`fe80::1%eth0`) nimmt IPv6Network nicht an.
    return str(ipaddress.IPv6Network((int(ip), IPV6_KEY_PREFIX), strict=False))
