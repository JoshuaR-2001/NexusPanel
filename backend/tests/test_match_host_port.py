"""match_host_env: Container-Port folgt dem Host-Port (Steam-Server, zweiter Server je Host)."""

from app.services.traefik import build_container_config

TEMPLATE = {
    "slug": "x", "image": "img", "routing": "udp", "default_port": 27016,
    "ports": [{"container": 27016, "protocol": "udp", "match_host_env": "SE_PORT"}],
    "environment": {}, "volumes": [],
}


def _build(allocated):
    return build_container_config(TEMPLATE, "s1-x", None, {"SE_PORT": "1"}, 1, 1024, allocated_ports=allocated)


def test_abweichender_host_port_wird_container_port():
    allocated = {"27016/udp": 27017}
    cfg = _build(allocated)
    assert cfg["ports"] == {"27017/udp": 27017}
    assert cfg["environment"]["SE_PORT"] == "27017"  # Panel gewinnt gegen game_config
    assert allocated == {"27016/udp": 27017}  # gespeicherte Zuweisung unverändert


def test_gleicher_port_bleibt():
    cfg = _build({"27016/udp": 27016})
    assert cfg["ports"] == {"27016/udp": 27016}
    assert cfg["environment"]["SE_PORT"] == "27016"


def test_ohne_angabe_unveraendert():
    tpl = {**TEMPLATE, "ports": [{"container": 27016, "protocol": "udp"}]}
    cfg = build_container_config(tpl, "s1-x", None, None, 1, 1024, allocated_ports={"27016/udp": 27017})
    assert cfg["ports"] == {"27016/udp": 27017}
    assert "SE_PORT" not in cfg["environment"]


def test_ausweichen_nie_auf_den_mc_router_port():
    """7777/tcp belegt: nicht 25565/tcp (mc-router), sondern der nächste freie."""
    from app.services.traefik import allocate_ports

    tpl = {"routing": "udp", "ports": [{"container": 7777, "protocol": "udp"}, {"container": 7777, "protocol": "tcp"}]}
    assert allocate_ports(tpl, {(7777, "udp"), (7777, "tcp")}) == {"7777/udp": 25566, "7777/tcp": 25566}
    # Minecraft (hostname-geroutet) behält seine Nummer.
    mc = {"routing": "tcp", "ports": [{"container": 25565, "protocol": "tcp"}]}
    assert allocate_ports(mc, set()) == {"25565/tcp": 25565}


# ---------- Dieselbe Container-Nummer in UDP und TCP: eine Host-Nummer ----------

SATISFACTORY = {"routing": "udp", "ports": [{"container": 7777, "protocol": "udp"}, {"container": 7777, "protocol": "tcp"},
                                            {"container": 8888, "protocol": "tcp"}]}


def test_udp_und_tcp_derselben_nummer_bekommen_eine_host_nummer():
    """Satisfactory kennt für 7777/udp und 7777/tcp nur eine Nummer (ein `-Port=`)."""
    from app.services.traefik import allocate_ports

    # 25565/tcp hält der mc-router: die erste in beiden Protokollen freie Nummer ist 25566.
    assert allocate_ports(SATISFACTORY, set()) == {"7777/udp": 25566, "7777/tcp": 25566, "8888/tcp": 25567}
    # Reihenfolge im Template egal, auch mit einem anderen Port dazwischen.
    gedreht = {"routing": "udp", "ports": SATISFACTORY["ports"][::-1]}
    assert allocate_ports(gedreht, set()) == {"8888/tcp": 25566, "7777/tcp": 25567, "7777/udp": 25567}


def test_gemeinsame_nummer_ueberspringt_in_einem_protokoll_belegte():
    from app.services.traefik import allocate_ports

    belegt = {(25566, "udp"), (25567, "tcp")}
    assert allocate_ports(SATISFACTORY, belegt) == {"7777/udp": 25568, "7777/tcp": 25568, "8888/tcp": 25566}


def test_gemeinsame_nummer_bleibt_im_bereich():
    from app.services.traefik import allocate_ports

    udp_voll = {(p, "udp") for p in range(25565, 30000)}
    assert allocate_ports(SATISFACTORY, set(udp_voll)) == {"7777/udp": 30000, "7777/tcp": 30000, "8888/tcp": 25566}
    # Keine in beiden Protokollen freie Nummer mehr: kein Port statt einem außerhalb des Bereichs.
    voll = udp_voll | {(30000, "udp")}
    assert allocate_ports(SATISFACTORY, voll) == {"7777/udp": None, "7777/tcp": None, "8888/tcp": 25566}


def test_andere_templates_bekommen_dieselben_ports_wie_vorher():
    """Erwartete Werte mit dem Stand vor der Änderung (27b7600) erzeugt: leerer Node, belegter Node."""
    from app.services.templates import load_all_templates
    from app.services.traefik import allocate_ports

    belegt = {(25565, "udp"), (25566, "udp"), (25566, "tcp"), (27016, "udp"), (25575, "tcp")}
    vorher = {
        "minecraft_java": ({"25565/tcp": 25565, "25575/tcp": 25575}, {"25565/tcp": 25565, "25575/tcp": 25576}),
        "minecraft_bedrock": ({"19132/udp": 25565}, {"19132/udp": 25567}),
        "valheim": ({"2456/udp": 25565, "2457/udp": 25566}, {"2456/udp": 25567, "2457/udp": 25568}),
        "space_engineers": ({"27016/udp": 27016}, {"27016/udp": 27017}),
        "space_engineers_wine": ({"27016/udp": 27016}, {"27016/udp": 27017}),
        "palworld": ({"8211/udp": 25565, "27015/udp": 27015}, {"8211/udp": 25567, "27015/udp": 27015}),
        "factorio": ({"34197/udp": 25565, "27015/tcp": 27015}, {"34197/udp": 25567, "27015/tcp": 27015}),
        "project_zomboid": ({"16261/udp": 25565, "16262/udp": 25566, "27015/tcp": 27015},
                            {"16261/udp": 25567, "16262/udp": 25568, "27015/tcp": 27015}),
        "python_runner": ({"8000/tcp": 25566}, {"8000/tcp": 25567}),
        # UDP und TCP auf 27015: beide waren und bleiben auf derselben Nummer.
        "cs2": ({"27015/udp": 27015, "27015/tcp": 27015, "27020/udp": 27020},) * 2,
        "garrys_mod": ({"27015/udp": 27015, "27015/tcp": 27015},) * 2,
    }
    templates = load_all_templates()
    for slug, (leer, voll) in vorher.items():
        assert allocate_ports(templates[slug], set()) == leer, slug
        assert allocate_ports(templates[slug], set(belegt)) == voll, slug
