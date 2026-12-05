"""Global one-to-one assignment: two farmer rows can never update the same SKU."""
from conftest import farmer, sku

from freshsync.models import Decision


def test_two_rows_never_share_a_sku(make_engine, tools):
    u = tools["units"]
    engine = make_engine([
        sku(2, "Yellow Capsicum - Natural", 250, "gm", 69, code="YEL250", units=u),
        sku(3, "Red Capsicum - Natural", 250, "gm", 65, code="RED250", units=u),
    ])
    rows = [farmer("Yellow Capsicum", "kg", 2, 0.25, 55, key="F2"),
            farmer("Yellow Bell Pepper", "gm", 500, 250, 55, key="F3")]  # different pack unit: not aggregated
    outcome = engine.run(rows)
    chosen = [d.chosen.sku.row for d in outcome.decisions if d.decision == Decision.AUTO]
    assert len(chosen) == len(set(chosen))
    assert outcome.conflicts and outcome.conflicts[0].item_code == "YEL250"
    loser = next(d for d in outcome.decisions if d.farmer.key != outcome.conflicts[0].winner)
    assert loser.decision == Decision.REVIEW and "also claimed" in loser.reasons[0]


def test_confident_row_keeps_its_sku_against_an_ambiguous_row(make_engine, tools):
    u = tools["units"]
    engine = make_engine([
        sku(2, "Yellow Capsicum - Natural", 250, "gm", 69, code="YEL250", units=u),
        sku(3, "Red Capsicum - Natural", 250, "gm", 65, code="RED250", units=u),
        sku(4, "Red Capsicum - Natural", 500, "gm", 125, code="RED500", units=u),
    ])
    rows = [farmer("Red Capsicum", "kg", 1, 0.25, 62, key="F2"),
            farmer("Yellow Capsicum", "kg", 1, 0.25, 60, key="F3"),
            farmer("Capsicum", "kg", 1, 0.25, 60, key="F4")]
    d = {x.farmer.key: x for x in engine.run(rows).decisions}
    assert d["F2"].decision == Decision.AUTO and d["F2"].chosen.sku.item_code == "RED250"
    assert d["F3"].decision == Decision.AUTO and d["F3"].chosen.sku.item_code == "YEL250"
    assert d["F4"].decision == Decision.REVIEW
