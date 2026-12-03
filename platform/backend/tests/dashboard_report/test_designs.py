"""The four report designs and the files they ship with."""
from app.modules.dashboard_report import designs


def test_four_designs_in_order():
    assert [d["key"] for d in designs.public()] == ["radial_tiles", "triangles", "mosaic", "blocks"]
    assert [d["label"] for d in designs.public()] == ["Radial Tiles", "Triangles", "Mosaic", "Blocks"]
    assert all(len(d["colours"]) == 4 for d in designs.public()) and designs.DEFAULT == "blocks"


def test_each_design_has_tokens_and_art():
    for key in designs.DESIGNS:
        folder = designs.TEMPLATES_DIR / "designs" / key
        assert (folder / "tokens.css").read_text().count("--") >= 6
        for art in ("cover.svg", "back.svg", "page.svg"):
            assert (folder / art).read_text().lstrip().startswith("<svg")


def test_logo_variant_per_cover():
    assert {k: d.logo for k, d in designs.DESIGNS.items()} == {
        "radial_tiles": "reversed", "triangles": "reversed", "mosaic": "reversed", "blocks": "normal"}


def test_logo_files_come_in_pairs():
    """The logo is optional until its file is added; when it is, the reversed copy must exist too."""
    names = designs.asset_names()
    originals = {n for n in names if n.startswith("sambodhi-logo.")}
    reversed_ = {n for n in names if n.startswith("sambodhi-logo-reversed.")}
    assert bool(originals) == bool(reversed_)
    assert designs.logo_file("normal") == (min(originals) if originals else None)
    assert designs.logo_file("reversed") == (min(reversed_) if reversed_ else None)


def test_assets_vendored_and_no_remote_fonts():
    assert {"apexcharts.min.js", "leaflet.js", "leaflet.css", "WorkSans-400.woff2"} <= designs.asset_names()
    for p in (designs.TEMPLATES_DIR / "designs").rglob("*"):
        if p.is_file():
            assert "fonts.googleapis" not in p.read_text(errors="ignore")
