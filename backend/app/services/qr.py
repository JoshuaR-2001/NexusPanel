"""QR-Codes als Data-URI.

Getrennt von `core/totp.py`, damit der TOTP-Kern ohne Fremdpaket auskommt und
gegen die RFC-Vektoren geprüft werden kann, ohne dass `segno` installiert sein
muss.

Ausgeliefert wird ein Data-URI statt eines eigenen Bild-Endpunkts: das Secret
steckt im QR-Code, und eine URL dorthin würde in Proxy- und Browser-Verläufen
landen. Die CSP des Panels erlaubt `img-src … data:`.
"""

import segno

# Fehlerkorrektur M (~15 %). L wäre kleiner, verzeiht aber Verschmutzung und
# schräge Kamerawinkel schlechter — bei einem Code, den jemand einmalig vom
# Bildschirm abscannt, ist M der bessere Kompromiss.
_ERROR_LEVEL = "m"

# Ruhezone von 4 Modulen ist im Standard vorgeschrieben; ohne sie scheitern
# viele Scanner, gerade wenn der Code direkt an einer Kartenkante sitzt.
_BORDER = 4

# Dunkel auf Weiß statt in Panel-Farben: invertierte oder kontrastarme
# QR-Codes lesen längst nicht alle Authenticator-Apps.
_DARK = "#111318"
_LIGHT = "#ffffff"


def build_data_uri(data: str, *, scale: int = 6) -> str:
    """Erzeugt einen QR-Code und gibt ihn als `data:image/svg+xml;…` zurück."""
    code = segno.make(data, error=_ERROR_LEVEL)
    return code.svg_data_uri(
        scale=scale,
        border=_BORDER,
        dark=_DARK,
        light=_LIGHT,
    )
