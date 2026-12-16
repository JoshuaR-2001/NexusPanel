from app.services import se_config

CFG = "<MyConfigDedicated><SessionSettings><TotalPCU>600000</TotalPCU></SessionSettings></MyConfigDedicated>"


def test_int_wird_auf_int32_begrenzt():
    # .NET liest diese Felder als Int32; ein groesserer Wert macht die ganze
    # cfg unlesbar und der Server startet nicht ("Premade world not found").
    out = se_config.merge_settings(CFG, {"SessionSettings.TotalPCU": 60000000000})
    assert "<TotalPCU>2147483647</TotalPCU>" in out
    assert se_config.parse_settings(out)["SessionSettings.TotalPCU"] == 2147483647


def test_schema_ist_in_sich_stimmig():
    # Ein doppelter Key oder ein Default, der nicht zum Typ passt (Kommawert
    # in einem Int-Feld), schreibt beim Speichern eine kaputte cfg.
    keys = [item[0] for item in se_config.SCHEMA]
    assert len(keys) == len(set(keys))
    for key, ftype, default, _g, label, options, _s in se_config.SCHEMA:
        assert label, key
        if ftype == "bool":
            assert isinstance(default, bool), key
        elif ftype == "int":
            assert isinstance(default, int) and not isinstance(default, bool), key
        elif ftype == "float":
            assert isinstance(default, (int, float)) and not isinstance(default, bool), key
        elif ftype == "enum":
            assert default in options, key
        else:
            assert ftype == "str" and isinstance(default, str), key


def test_neue_felder_werden_angelegt_und_gelesen():
    out = se_config.merge_settings(CFG, {
        "MessageOfTheDay": "Willkommen <Pilot> & Co",
        "SessionSettings.GridStorageMinutesPerPCU": 0.001,
        "SessionSettings.GlobalEncounterTimer": "20.7",  # Int-Feld: kein Kommawert in die cfg
        "SessionSettings.EnableRecoil": False,
    })
    assert "<GlobalEncounterTimer>15</GlobalEncounterTimer>" in out  # Default statt 20.7
    got = se_config.parse_settings(out)
    assert got["MessageOfTheDay"] == "Willkommen <Pilot> & Co"
    assert got["SessionSettings.GridStorageMinutesPerPCU"] == 0.001
    assert isinstance(got["SessionSettings.GlobalEncounterTimer"], int)
    assert got["SessionSettings.EnableRecoil"] is False
    assert "<TotalPCU>600000</TotalPCU>" in out  # Bestehendes bleibt
