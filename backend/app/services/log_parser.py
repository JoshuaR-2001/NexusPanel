"""Log-Parser für Spielerlisten aus Container-Logs."""

import logging
import re
from dataclasses import dataclass
from re import _constants, _parser  # Parse-Baum von `re` (CPython ≥ 3.11)

logger = logging.getLogger(__name__)

# M3: Grenzen gegen Regex-DoS. Die Patterns stammen aus Templates (per
# Template-Builder auch von Custom-Templates), also potentiell user-nah.
# Python re hat kein natives Timeout — wir verhindern katastrophales
# Backtracking stattdessen durch harte Grenzen an Pattern und Input.
_MAX_PATTERN_LEN = 200
# 2048 statt 512: Satisfactory-"Login request"-Zeilen sind ~1100 Zeichen lang
# (Name= und RepData= liegen hinter Zeichen 512). Bleibt hart begrenzt (M3).
_MAX_LINE_LEN = 2048
_MAX_LINES = 10000

# Verschachtelte Quantoren wie `(a+)+$` oder `^(\w+\s?)*$` sind der klassische
# ReDoS-Trigger: exponentielles Backtracking, bei dem schon 30 Zeichen Minuten
# kosten. Eine Textsuche nach `)+` erkennt das nicht zuverlässig (`(a+)+$` etwa
# nicht) — deshalb wird der Parse-Baum von `re` selbst durchlaufen.
_REPEAT_OPS = (_constants.MAX_REPEAT, _constants.MIN_REPEAT, getattr(_constants, "POSSESSIVE_REPEAT", None))
# Ab dieser Obergrenze zählt eine Wiederholung als „groß“ — `{3}` um einen
# inneren Quantor (IP-Adressen) bleibt erlaubt, `*`, `+` und `{1,100}` nicht.
_LARGE_REPEAT = 10


def _is_large_repeat(hi: int) -> bool:
    return hi == _constants.MAXREPEAT or hi > _LARGE_REPEAT


def _subpatterns(av):
    if isinstance(av, _parser.SubPattern):
        yield av
    elif isinstance(av, (tuple, list)):
        for item in av:
            yield from _subpatterns(item)


def _catastrophic(sub, inside_large_repeat: bool = False) -> bool:
    """Große Wiederholung oder Alternative innerhalb einer großen Wiederholung?"""
    for op, av in sub:
        if op in _REPEAT_OPS:
            _lo, hi, inner = av
            if _is_large_repeat(hi):
                if inside_large_repeat:
                    return True
                if _catastrophic(inner, True):
                    return True
                continue
            if _catastrophic(inner, inside_large_repeat):
                return True
            continue
        if op is _constants.BRANCH and inside_large_repeat:
            return True  # `(?:a|aa)+` — überlappende Alternativen backtracken ebenso exponentiell
        if any(_catastrophic(s, inside_large_repeat) for s in _subpatterns(av)):
            return True
    return False


def is_catastrophic_pattern(pattern: str) -> bool:
    """True, wenn das Muster katastrophales Backtracking erlaubt (oder nicht parsebar ist)."""
    try:
        return _catastrophic(_parser.parse(pattern))
    except Exception:
        return True


@dataclass
class ParsedPlayer:
    name: str
    identifier: str = ""  # Steam-ID, UUID etc.


def safe_compile(pattern: str) -> re.Pattern | None:
    """M3: Pattern-Länge und Backtracking-Struktur prüfen, dann kompilieren; bei Problem None + Log."""
    if not isinstance(pattern, str) or len(pattern) > _MAX_PATTERN_LEN:
        logger.warning(
            "log_parser: Pattern verworfen (Länge %s > %s)",
            len(pattern) if isinstance(pattern, str) else "?",
            _MAX_PATTERN_LEN,
        )
        return None
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        logger.warning("log_parser: Ungültiges Regex-Pattern verworfen: %s", exc)
        return None
    if is_catastrophic_pattern(pattern):
        logger.warning(
            "log_parser: Pattern verworfen (verschachtelte Quantoren, ReDoS-Risiko): %r",
            pattern[:80],
        )
        return None
    return compiled


_safe_compile = safe_compile


def _iter_bounded_lines(text: str):
    """Iteriert Zeilen bis _MAX_LINES, kürzt Zeilen auf _MAX_LINE_LEN."""
    for idx, line in enumerate(text.splitlines()):
        if idx >= _MAX_LINES:
            break
        if len(line) > _MAX_LINE_LEN:
            line = line[:_MAX_LINE_LEN]
        yield line


def parse_players_from_logs(logs: str, pattern: str) -> list[ParsedPlayer]:
    """Spieler aus Container-Logs anhand eines Regex-Patterns extrahieren.

    Das Pattern muss mindestens eine Capture-Group haben (Spielername).
    Eine optionale zweite Group wird als Identifier genutzt.

    M3: Pattern-Länge, Zeilenlänge und Zeilenzahl sind hart limitiert
    (siehe Modul-Konstanten). Verhindert Regex-DoS über extreme Inputs;
    da Python-re keinen Timeout kennt, ist Input-Bounding die einzige
    portable Absicherung.
    """
    players: dict[str, ParsedPlayer] = {}
    regex = _safe_compile(pattern)
    if regex is None:
        return []

    for line in _iter_bounded_lines(logs):
        match = regex.search(line)
        if match:
            groups = match.groups()
            if len(groups) >= 2:
                # Erstes Match = Identifier, zweites = Name
                name = groups[1].strip()
                identifier = groups[0].strip()
            elif len(groups) == 1:
                name = groups[0].strip()
                identifier = ""
            else:
                continue

            # Letztes Vorkommen zählt (aktuellster Status)
            players[name] = ParsedPlayer(name=name, identifier=identifier)

    return list(players.values())


def _extract_name_and_id(match: "re.Match[str]") -> tuple[str, str]:
    """Name/Identifier aus einem Match lesen.

    Bevorzugt Named Groups ``name``/``id``; Fallback auf Positionsgruppen
    (1 Gruppe = Name, 2 Gruppen = Identifier, Name — wie parse_players_from_logs).
    """
    gd = match.groupdict()
    if gd.get("name") or gd.get("id"):
        return (gd.get("name") or "").strip(), (gd.get("id") or "").strip()
    groups = match.groups()
    if len(groups) >= 2:
        return groups[1].strip(), groups[0].strip()
    if len(groups) == 1:
        return groups[0].strip(), ""
    return "", ""


def parse_players_stateful(
    logs: str, join_pattern: str, leave_pattern: str
) -> list[ParsedPlayer]:
    """Spielerliste mit Join- UND Leave-Erkennung aus Container-Logs.

    Zeilen werden chronologisch verarbeitet: ein Join-Match fügt den Spieler
    hinzu, ein Leave-Match entfernt ihn. Reconnects (Leave gefolgt von neuem
    Join) ergeben damit den korrekten Endzustand.

    Matching-Schlüssel ist der Identifier (Named Group ``id``), falls das
    Join-Pattern einen liefert — sonst der Name. Das Leave-Pattern braucht
    mindestens eine Gruppe (``id`` oder Positionsgruppe 1) mit demselben
    Schlüssel. Input-Bounding wie parse_players_from_logs (M3).
    """
    join_re = _safe_compile(join_pattern)
    leave_re = _safe_compile(leave_pattern)
    if join_re is None or leave_re is None:
        return []

    players: dict[str, ParsedPlayer] = {}
    for line in _iter_bounded_lines(logs):
        match = join_re.search(line)
        if match:
            name, identifier = _extract_name_and_id(match)
            if not name:
                continue
            players[identifier or name] = ParsedPlayer(name=name, identifier=identifier)
            continue
        match = leave_re.search(line)
        if match:
            _, identifier = _extract_name_and_id(match)
            key = identifier or (match.groups()[0].strip() if match.groups() else "")
            players.pop(key, None)

    return list(players.values())


def parse_palworld_player_list(response: str) -> list[ParsedPlayer]:
    """Palworld ShowPlayers-RCON-Antwort parsen.

    Format (mit Header):
        name,playeruid,steamid
        Alice,12345678,76561198000000000
        Bob,87654321,76561198111111111

    Der identifier ist die SteamID (fuer KickPlayer/BanPlayer mit steam_ prefix).
    PlayerUId ist nicht nutzbar fuer Palworld RCON.
    """
    players: list[ParsedPlayer] = []
    for line in response.splitlines():
        line = line.strip()
        if not line:
            continue
        # Header-Zeile ueberspringen
        if line.lower().startswith("name,") or line.lower().startswith("name "):
            continue
        parts = [p.strip() for p in line.split(",")]
        if not parts or not parts[0]:
            continue
        name = parts[0]
        # SteamID als identifier verwenden (fuer KickPlayer/BanPlayer)
        #steam_id = parts[2] if len(parts) >= 3 else ""
        identifier = parts[2] if len(parts) >= 3 else (parts[1] if len(parts) >= 2 else "")
        players.append(ParsedPlayer(name=name, identifier=identifier))
    return players


def parse_rcon_player_list(response: str, parse_regex: str) -> list[ParsedPlayer]:
    """Spielerliste aus RCON-Antwort parsen.

    Für Minecraft: 'There are X of a max of Y players online: player1, player2'
    Für Factorio: '  player1 (online)\n  player2 (online)'
    """
    players: list[ParsedPlayer] = []

    # M3: gleiche Absicherung wie oben — Pattern und Input begrenzen.
    regex = _safe_compile(parse_regex)
    if regex is None:
        return []

    # Minecraft-Format
    if "players online:" in response.lower():
        # Response wird als Ganzes gematcht, hier nur Länge begrenzen.
        bounded_response = response[: _MAX_LINE_LEN * 4]
        match = regex.search(bounded_response)
        if match and len(match.groups()) >= 3:
            player_list = match.group(3).strip()
            if player_list:
                for name in player_list.split(", "):
                    name = name.strip()
                    if name:
                        players.append(ParsedPlayer(name=name))
        return players

    # Generisches Format: jede Zeile matchen
    for line in _iter_bounded_lines(response):
        match = regex.search(line)
        if match:
            name = match.group(1).strip()
            if name:
                players.append(ParsedPlayer(name=name))

    return players
