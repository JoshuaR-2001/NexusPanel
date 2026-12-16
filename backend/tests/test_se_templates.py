"""Space-Engineers-Templates: Standard (Proton) und Ausweich-Variante (Wine 9)."""

import re
from pathlib import Path

from app.services.se_config import synced_session_tags
from app.services.template_seed import _build_seed_payload
from app.services.templates import TEMPLATES_DIR, load_all_templates

STANDARD = TEMPLATES_DIR / "space_engineers"
WINE = TEMPLATES_DIR / "space_engineers_wine"


def test_sync_tags_match_panel_schema():
    """Der Welt-Save gewinnt gegen die cfg: Ein Feld, das im Startscript fehlt,
    lässt sich im Panel setzen und kommt trotzdem nie im Spiel an."""
    script = (STANDARD / "scripts" / "start.sh").read_text(encoding="utf-8")
    tags = re.search(r'SYNC_TAGS="([^"]*)"', script).group(1).split()
    assert sorted(tags) == sorted(synced_session_tags())


def test_wine_variant_shares_script_and_default_config():
    for rel in ("scripts/start.sh", "files/SpaceEngineers-Dedicated.cfg"):
        assert (WINE / rel).read_bytes() == (STANDARD / rel).read_bytes(), rel


def test_both_variants_load_with_se_features():
    templates = load_all_templates()
    for slug in ("space_engineers", "space_engineers_wine"):
        tpl = templates[slug]
        assert "{{file:" not in tpl["command_template"]
        # Zweiter SE-Server je Node: Container-Port folgt dem Host-Port.
        assert tpl["ports"][0]["match_host_env"] == "SE_PORT"
        assert not tpl.get("rcon")
        tabs = [t["type"] for t in _build_seed_payload(tpl)["tabs"]]
        assert "builtin:se-mods" in tabs and "builtin:players" in tabs
    assert templates["space_engineers"]["image"].startswith("nexus/space-engineers-ng:")


def test_stop_signal_is_forwarded():
    """Auf SIGTERM reagiert SE nicht; ohne Weiterleitung als SIGINT endet jeder
    Stopp nach 30 s im SIGKILL ohne Speichern."""
    script = (STANDARD / "scripts" / "start.sh").read_text(encoding="utf-8")
    assert "trap " in script and "kill -INT" in script
    assert "exec wine" not in script


def test_image_tag_matches_dockerfile_in_repo():
    """install.sh images baut den Tag aus der Marker-Zeile — er muss der des Templates sein."""
    repo = Path(__file__).resolve().parents[2]
    dockerfile = (repo / "images" / "space-engineers-ng" / "Dockerfile").read_text(encoding="utf-8")
    tag = re.search(r"^# nexus-image: (\S+)$", dockerfile, re.M).group(1)
    assert tag == load_all_templates()["space_engineers"]["image"]
