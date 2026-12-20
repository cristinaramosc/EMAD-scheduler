"""El dinar es dibuixa en gris (no en blau d'assignatura) i no compta com a classe."""

from services.schedule_pdf_exporter import _KIND_STYLE, build_schedule_pdf, classify_activity


def _act(subject, **extra):
    base = {"subject": subject, "day": "Dilluns", "start": "13:00", "duration": 2,
            "teacher": "Inno", "group": "", "room": ""}
    base.update(extra)
    return base


def test_dinar_has_its_own_grey_kind():
    assert classify_activity(_act("Dinar")) == "dinar"
    assert classify_activity(_act("dinar")) == "dinar"
    assert _KIND_STYLE["dinar"][0] != _KIND_STYLE["subject"][0]


def test_pdf_with_dinar_builds():
    data = build_schedule_pdf(
        [_act("Dinar"), _act("WEB", start="9:00", group="1r APGI")],
        teachers=[{"name": "Inno"}],
    ).read()
    assert data[:5] == b"%PDF-"
