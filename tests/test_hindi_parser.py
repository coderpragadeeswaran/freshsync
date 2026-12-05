import pytest


@pytest.mark.parametrize("text,value,unit", [
    ("आधा किलो", 0.5, "kg"),
    ("एक किलो", 1, "kg"),
    ("ढाई सौ ग्राम", 250, "g"),
    ("ढाई सौ", 250, None),
    ("ढाई  सौ ", 250, None),
    ("सवा लीटर - One liter and Two Fifty", 1.25, "l"),
    ("पौने दो किलो", 1.75, "kg"),
    ("डेढ़ - One and Half Liter", 1.5, None),
    ("साढ़े सात सौ ग्राम", 750, "g"),
    ("दो सौ पचास ग्राम", 250, "g"),
    ("पाँच किलो (Heavy DISCOUNTED)", 5, "kg"),
    ("पांच किलो", 5, "kg"),
    ("तीन सौ", 300, None),
    ("एक", 1, None),
    ("एक दर्जन", 12, None),
    ("ढाई सौ - Two Fifty", 250, None),
    ("Twofifty Gm", 250, "g"),
    ("आधा किलो - Rs.30 refund on glass jar return", 0.5, "kg"),
    ("1.25kg - Each One Punnet", 1.25, "kg"),
])
def test_parse_quantities(tools, text, value, unit):
    parsed = tools["qparser"].parse(text)
    assert parsed is not None and parsed.value == pytest.approx(value) and parsed.unit == unit


@pytest.mark.parametrize("text,low,high", [("450-550 gm", 450, 550), ("950 - 1050 gm", 950, 1050),
                                           ("Approx 500 - 600  gm", 500, 600), ("700gm to 900gm", 700, 900)])
def test_parse_ranges(tools, text, low, high):
    parsed = tools["qparser"].parse(text)
    assert parsed.is_range and (parsed.low, parsed.high, parsed.unit) == (low, high, "g")


@pytest.mark.parametrize("text", ["Red", "In Glass Jar", "Rs.30 refund on glass jar return", "-", ""])
def test_no_quantity(tools, text):
    assert tools["qparser"].parse(text) is None


def test_cross_check(tools):
    q = tools["qparser"]
    ok = [("आधा किलो", 500, "gm"), ("ढाई सौ", 250, "gm"), ("एक", 1, "Piece"), ("सवा लीटर", 1250, "ml"),
          ("450-550 gm", 500, "gm"), ("950 - 1050 gm", 1, "Piece"), ("3 ft tall", 1, "Piece")]
    for text, qty, unit in ok:
        assert q.cross_check(text, qty, unit, 0.02, 0.10) is None, text
    assert "1 kg" in q.cross_check("एक किलो", 205, "gm", 0.02, 0.10)
    assert q.cross_check("पाँच", 7, "Piece", 0.02, 0.10) is not None
    assert q.cross_check("आधा लीटर", 500, "gm", 0.02, 0.10) is not None
