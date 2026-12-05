from freshsync.matching.normalizer import nfkc_lower, strip_punctuation


def test_nfkc_lowercase_and_dashes():
    assert nfkc_lower("  ＰＡＰＡＹＡ – Ｎatural ") == "papaya - natural"


def test_strip_punctuation_keeps_devanagari_vowel_signs():
    assert strip_punctuation("आधा किलो=>") == "आधा किलो"


def test_noise_words_and_phrases_removed(tools):
    n = tools["normalizer"]
    assert n.normalize("Palak / Spinach - Natural") == "palak spinach"
    assert n.normalize("Royal Delicious Red Apple - Natural (From Manali) (DISCOUNTED)") == "royal delicious red apple"
    assert n.normalize("Baby Spinach (Tue-Fri)") == "baby spinach"
    assert n.normalize("Parsley - (Day After Delivery)") == "parsley"
    assert n.normalize("Banana Whole Bunch (Pre-Order till 24th night)") == "banana whole bunch"
    assert n.normalize("Kanji Traditional Drink (Beetroot) - Natural (25 rs refund on glass jar return)") == \
        "kanji traditional drink beetroot"
    assert n.normalize("Beetroot Ooty") == "beetroot"
    assert n.normalize("Cauliflower, 1 pc") == "cauliflower"


def test_slash_and_bracket_aliases_become_forms(tools):
    n = tools["normalizer"]
    forms = {(f.text, f.kind) for f in n.forms("Palak / Spinach - Natural")}
    assert {("palak", "alt"), ("spinach", "alt"), ("palak spinach", "primary")} <= forms
    forms = {f.text for f in n.forms("Rose Apple/Panneer - Natural")}
    assert {"rose apple", "panneer"} <= forms
    forms = {(f.text, f.kind) for f in n.forms("Chalta Fruit (Elephant Apple) - From West Bengal")}
    assert ("elephant apple", "alias") in forms


def test_singularisation(tools):
    n = tools["normalizer"]
    assert n.normalize("Mangoes Bananas Leaves Grapes") == "mango banana leaf grape"


def test_profile_canonical_forms_and_modifiers(tools):
    a = tools["analyzer"]
    p = a.analyze("Palak / Spinach - Natural")
    assert p.primary.canonical == "spinach" and "spinach" in p.heads
    p = a.analyze("Raw Banana (For Curry) - Natural")
    assert p.modifiers == {"ripeness": {"raw"}} and "banana" in p.known_heads
    assert a.analyze("Capsicum Yellow").key == a.analyze("Yellow Capsicum").key
