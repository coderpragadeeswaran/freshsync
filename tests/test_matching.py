"""Synonyms, typos, decoy blocking, modifier conflicts and the two-stage resolution."""
from conftest import farmer, sku

from freshsync.models import Decision


def _catalogue(t):
    u, q = t["units"], t["qparser"]
    return [
        sku(2, "Palak / Spinach - Natural", 1, "Bundle", 29, code="PALAK", sub="Leafy Vegetables", units=u),
        sku(3, "Baby Spinach (Tue-Fri)", 1, "Bundle", 48, code="BABY", category="Not Used", units=u),
        sku(4, "Malbar Spinach  - Natural", 1, "Bundle", 26, code="MALBAR", units=u),
        sku(5, "Red Capsicum - Natural", 250, "gm", 65, code="RED250", child="ढाई सौ", units=u),
        sku(6, "Red Capsicum - Natural", 500, "gm", 125, code="RED500", child="आधा किलो", units=u),
        sku(7, "Yellow Capsicum - Natural", 250, "gm", 69, code="YEL250", child="ढाई सौ ग्राम", units=u),
        sku(8, "Yellow Capsicum - Natural", 500, "gm", 125, code="YEL500", child="450-550 gm", units=u),
        sku(9, "Kanji Traditional Drink (Beetroot) - Natural", 250, "ml", 99, code="KANJI",
            category="Ready to Eat", sub="Drinks", units=u),
        sku(10, "Papaya", 1, "Piece", 55, code="PAPAYA", child="950 - 1050 gm", units=u, qparser=q),
    ]


def _decide(make_engine, tools, f):
    engine = make_engine(_catalogue(tools))
    return engine.run([f]).decisions[0]


def test_synonym_palak_matches_spinach_not_baby_or_malabar(make_engine, tools):
    d = _decide(make_engine, tools, farmer("Palak", "Bundle", 45, 1, 29, 30, category="Leafy Vegetables"))
    assert d.decision == Decision.AUTO and d.chosen.sku.item_code == "PALAK"
    assert d.match.margin >= 8


def test_reordered_synonym_and_typo_variants(make_engine, tools):
    for name in ("Spinach Palak", "Shimla Mirch Yellow", "Capsicum Yellow", "Yelow Capsicm"):
        unit, pack = ("Bundle", 1) if "Palak" in name else ("kg", 0.25)
        d = _decide(make_engine, tools, farmer(name, unit, 2, pack, 55 if unit == "kg" else 29))
        expected = "PALAK" if "Palak" in name else "YEL250"
        assert d.chosen is not None and d.chosen.sku.item_code == expected, name
        assert d.decision == Decision.AUTO, (name, d.reasons)


def test_modifier_conflict_yellow_vs_red(make_engine, tools):
    d = _decide(make_engine, tools, farmer("Yellow Capsicum", "kg", 2, 0.25, 55))
    red = next(pm.best for pm in d.match.parents if pm.parent.name.startswith("Red"))
    assert any("colour" in c for c in red.hard_conflicts)
    assert d.chosen.sku.item_code == "YEL250"


def test_red_only_catalogue_does_not_auto_match_yellow(make_engine, tools):
    u = tools["units"]
    engine = make_engine([sku(5, "Red Capsicum - Natural", 250, "gm", 65, code="RED250", units=u)])
    d = engine.run([farmer("Yellow Capsicum", "kg", 2, 0.25, 55)]).decisions[0]
    assert d.decision != Decision.AUTO


def test_decoy_beetroot_never_matches_kanji_drink(make_engine, tools):
    d = _decide(make_engine, tools, farmer("Beetroot Ooty", "kg", 1.5, 0.5, 59, 60))
    assert d.decision == Decision.UNMATCHED
    nearest = d.match.nearest
    assert nearest.sku.item_code == "KANJI" and nearest.blocked and "blocked" in nearest.block_reason
    assert "rejected" in d.reasons[0]


def test_variant_selected_by_pack_size(make_engine, tools):
    d = _decide(make_engine, tools, farmer("Yellow Capsicum", "kg", 2, 0.25, 55))
    assert d.chosen.sku.item_code == "YEL250" and d.chosen.conversion.packs == 8
    d = _decide(make_engine, tools, farmer("Yellow Capsicum", "kg", 2, 0.5, 120, 130))
    assert d.chosen.sku.item_code == "YEL500" and d.chosen.conversion.packs == 4


def test_range_estimate_is_flagged(make_engine, tools):
    d = _decide(make_engine, tools, farmer("Papaya", "kg", 5, 1, 55, category="Fruits"))
    assert d.decision == Decision.AUTO and d.chosen.conversion.estimated and d.chosen.conversion.packs == 5
    assert any("estimated conversion" in f for f in d.flags)


def test_no_matching_variant_goes_to_review_with_suggestion(make_engine, tools):
    d = _decide(make_engine, tools, farmer("Yellow Capsicum", "kg", 2, 1, 200))
    assert d.decision == Decision.REVIEW
    assert any("no variant matches the pack size" in r for r in d.reasons)
    assert d.chosen.conversion.suggested_packs in (4, 8)


def test_reason_string_lists_every_signal(make_engine, tools):
    d = _decide(make_engine, tools, farmer("Palak", "Bundle", 45, 1, 29, 30, category="Leafy Vegetables"))
    for name in ("lexical", "head_noun", "category", "variant_fit", "price"):
        assert name in d.chosen.reason
