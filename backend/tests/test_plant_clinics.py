# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The plant-clinic directory a referral sends a farmer to.

Every entry was copied from the institution's own page on 2026-12-22 and
carries that page in its `source`. These tests cannot re-check an address
offline; what they can hold is the part that makes a referral usable — a
district the rest of the app recognises, somebody who can be reached, and a
nearest-first order that starts with the farmer's own district rather than
with whichever name sorts first.
"""

import json

from app.config import KB_DIR
from app.kb import get_kb

MAHARASHTRA = {
    d["name"] for d in
    json.loads((KB_DIR / "india_districts.json").read_text(encoding="utf-8"))["states"]["Maharashtra"]["districts"]
}


def test_every_lab_sits_in_a_district_the_app_knows():
    """A district spelled the way this directory feels like spelling it would
    never match a farm, and the referral would silently fall back to a lab in
    another corner of the state."""
    kb = get_kb()
    assert [lab["id"] for lab in kb.clinics["labs"] if lab["district"] not in MAHARASHTRA] == []


def test_every_jurisdiction_names_districts_the_app_knows():
    kb = get_kb()
    unknown = [(key, d) for key, u in kb.clinics["universities"].items()
               for d in u["districts"] if d not in MAHARASHTRA]
    assert unknown == []


def test_every_lab_can_be_reached_and_says_where_it_was_read_from():
    kb = get_kb()
    for lab in kb.clinics["labs"]:
        view = kb.lab_view(lab, "en")
        assert view["phone"] or (view["university"] or {}).get("phone"), lab["id"]
        assert view["source"], lab["id"]


def test_every_lab_has_an_address_to_carry_a_sample_to():
    """The farmer is told to be there within two days. Half the centres used to
    be a name and a telephone number."""
    assert [lab["id"] for lab in get_kb().clinics["labs"] if not (lab.get("address") or "").strip()] == []


def test_a_lab_with_no_telephone_of_its_own_offers_its_universitys():
    """Several Krishi Vigyan Kendras publish no number. Inventing one would be
    worse than any of this, so the university behind the centre is shown."""
    kb = get_kb()
    quiet = [lab for lab in kb.clinics["labs"] if not lab.get("phone")]
    assert quiet, "the fixture for this case is the directory itself"
    for lab in quiet:
        assert kb.lab_view(lab, "en")["university"]["phone"]


def test_the_nearest_lab_is_the_one_in_the_farmers_own_district():
    kb = get_kb()
    for district in ("Bhandara", "Wardha", "Pune", "Nashik"):
        assert kb.suggested_lab(district)["district"] == district


def test_a_district_with_no_clinic_is_offered_its_own_universitys_campus():
    """Marathwada has no Krishi Vigyan Kendra in this directory, so a farmer in
    Latur is sent to Parbhani — the university whose jurisdiction they are in —
    and not to whichever centre happens to sort first."""
    assert get_kb().suggested_lab("Latur")["id"] == "vnmkv"


def test_a_centre_that_publishes_a_telephone_is_offered_before_one_that_does_not():
    kb = get_kb()
    akola = kb.labs_for("Akola")
    assert akola[0]["phone"]


def test_the_name_a_farmer_reads_is_in_their_language():
    kb = get_kb()
    lab = kb.lab("kvk_sakoli")
    assert kb.lab_name(lab, "en") == "Krishi Vigyan Kendra, Sakoli"
    assert kb.lab_name(lab, "mr").startswith("कृषी विज्ञान केंद्र")
    assert kb.lab_name(lab, "hi").startswith("कृषि विज्ञान केंद्र")


def test_the_sampling_steps_are_authored_in_all_three_languages():
    kb = get_kb()
    en = kb.sampling_steps("disease", "en")
    assert len(en) >= 5
    for lang in ("hi", "mr"):
        assert len(kb.sampling_steps("disease", lang)) == len(en)
        assert kb.sampling_steps("disease", lang) != en


def test_a_directory_whose_lab_can_be_reached_by_nobody_is_refused():
    """The validation, not the data: a KVK with no telephone, no email and no
    university behind it is a dead end, and the knowledge base refuses it."""
    from app.kb import validate_clinics

    kb = get_kb()
    broken = dict(kb.clinics)
    broken["labs"] = [{"id": "nowhere", "kind": "kvk", "university": None, "district": "Bhandara",
                       "place": {"en": "Nowhere", "hi": "कहीं नहीं", "mr": "कुठेही नाही"},
                       "source": "made up"}]
    errors = validate_clinics(type(kb)(crops=kb.crops, targets=kb.targets, advisories=kb.advisories,
                                       cues=kb.cues, rules=kb.rules, pesticides=kb.pesticides,
                                       clinics=broken))
    assert any("nobody can be reached" in e for e in errors)


def test_the_konkan_is_sent_to_its_own_centres():
    """It had none here: its rice farmers were sent over the ghats to Satara,
    and before that to the cotton institute in Nagpur."""
    kb = get_kb()
    for district, lab in {"Raigad": "kvk_roha", "Palghar": "kvk_kosbad", "Sindhudurg": "kvk_kirlos"}.items():
        assert kb.suggested_lab(district, "rice")["id"] == lab
    assert {lab["id"] for lab in kb.labs_for("Ratnagiri", "rice")[:2]} == {"dbskkv", "kvk_lanja"}
    # No centre of their own: the nearest of the same university.
    for district in ("Thane", "Mumbai", "Mumbai Suburban"):
        assert kb.suggested_lab(district, "rice")["university"] == "dbskkv"


def test_a_district_with_no_university_here_is_sent_to_the_closest_town_not_the_first_name():
    kb = get_kb()
    clinics = {**kb.clinics,
               "universities": {k: u for k, u in kb.clinics["universities"].items() if k != "dbskkv"},
               "labs": [lab for lab in kb.clinics["labs"] if lab["university"] != "dbskkv"]}
    without = type(kb)(crops=kb.crops, targets=kb.targets, advisories=kb.advisories, cues=kb.cues,
                       rules=kb.rules, pesticides=kb.pesticides, clinics=clinics)
    assert without.suggested_lab("Ratnagiri", "rice")["district"] in ("Satara", "Kolhapur", "Sangli")
    assert without.suggested_lab("Sindhudurg", "rice")["district"] == "Kolhapur"
    assert without.suggested_lab("Thane", "rice")["district"] in ("Pune", "Nashik")


def test_a_cotton_institute_is_not_offered_for_rice_even_next_door():
    kb = get_kb()
    assert kb.suggested_lab("Nagpur", "rice")["id"] != "cicr_nagpur"
    assert "cicr_nagpur" in [lab["id"] for lab in kb.labs_for("Nagpur", "cotton")[:2]]
    assert kb.labs_for("Nagpur", "rice")[-1]["id"] == "cicr_nagpur"   # still there to be picked


def test_a_field_outside_the_directorys_districts_is_placed_by_where_it_is():
    """Belagavi, over the border: no town listed, but the field has a position."""
    assert get_kb().suggested_lab("Belagavi", "rice", (15.85, 74.5))["district"] == "Sindhudurg"


def test_every_district_has_a_town_and_every_town_is_in_maharashtra():
    towns = get_kb().clinics["district_towns"]
    assert set(towns) == MAHARASHTRA
    for name, t in towns.items():
        assert 15.6 <= t["lat"] <= 22.1 and 72.6 <= t["lon"] <= 80.9, name
        assert t["wikidata"].startswith("Q"), name
