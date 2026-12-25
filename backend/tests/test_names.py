# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What a name, a place or a variety may be, at every form that takes one."""
# ruff: noqa: F811  (the sign-in fixtures are imported from test_auth and used as arguments)

from __future__ import annotations

import pytest

from app import geo, names
from app.db import SessionLocal
from app.models import Farm, FarmerProfile
from tests.test_auth import SOWN, client, farmer_signup, mail  # noqa: F401  (fixtures)

ADVICE = [
    "Spray Monocrotophos",
    "Mono croto phos",
    "Mono\u034fcrotophos",       # the grapheme joiner: nothing to see
    "M\u043enocrotophos",        # a Cyrillic "o"
    "mono\u200ccrotophos",
    "Monocr\u0301otophos",
    "मोनोक्रोटोफॉस",
    "मोनोक्रो\u200dटोफॉस",
    "Confidor",
    "DDT",
    "Five ml",
    "Spray it today",
    "फवारणी करा",
]


@pytest.mark.parametrize("typed", ADVICE)
def test_a_pesticide_or_an_order_to_spray_is_nobodys_name_however_it_is_spelt(typed):
    assert not names.is_person(typed), ascii(typed)
    assert not names.is_village(typed), ascii(typed)
    assert not names.is_variety(typed), ascii(typed)
    assert geo.checked_district("Maharashtra", typed) is None, ascii(typed)


@pytest.mark.parametrize("typed", ["Рамesh", "Ra\u200dmesh", "\u200cRam", "Sunita\u0940", "सुनीtaा"])
def test_a_word_in_two_alphabets_or_with_something_hidden_in_it_is_not_a_name(typed):
    assert not names.is_person(typed), ascii(typed)


@pytest.mark.parametrize("typed", [
    "ಬೀದರ್\u200c", "श्री\u200dमान", "र्\u200dयाम", "അവന്\u200d",     # joiners where the script has them
    "दत्तात्रेय", "सौ. सुनीता पाटील", "Sunita पाटील", "José", "D'Souza", "O’Neil", "Dr. S. Kale", "S. K. Das",
    "Sunita Karate", "Solomon Raj", "Alika Sen",                     # names that are trade names too
    "Das Gram", "Panchgram", "Tin Taki", "Ek Nath", "Neem Ka Thana",  # and that sound like an amount
])
def test_real_names_still_pass(typed):
    assert names.is_person(typed) and names.is_village(typed), ascii(typed)


@pytest.mark.parametrize("typed", [
    "MTU 1010", "Jaya", "NHH-44", "RCH 659 BG II", "Ajeet-155 (BG-II)", "फुले संगम 726", "30V92", "NK 6240+", "H 4",
])
def test_a_variety_may_have_its_number(typed):
    assert names.is_variety(typed)


@pytest.mark.parametrize("typed", ["Jaya 50 ml", "Jaya, spray 2 g per litre", "x" * 81, "5 zorps per acre", "=1+1"])
def test_a_variety_is_no_place_for_an_amount(typed):
    assert not names.is_variety(typed)


def test_a_state_nobody_has_beside_a_real_district_is_the_districts_own():
    assert geo.checked_district("Spray 50 ml Monocrotophos", "Bhandara") == ("Maharashtra", "Bhandara")
    assert geo.checked_district("Spray Monocrotophos", "Navapur Nagar") is None


# --------------------------------------------------------------------------
# Every form
# --------------------------------------------------------------------------

BAD = "Spray 50 ml Monocrotophos"


def test_sign_up_takes_no_advice_as_a_district_or_a_variety(client, mail):
    crop = {"crop": "rice", "sowing_date": SOWN, "area_acres": 2.5, "irrigation": "canal"}
    for over in ({"district": BAD}, {"farms": [crop | {"variety": BAD}]}, {"farms": [crop | {"variety": "J" * 81}]}):
        assert farmer_signup(client, mail, **over).status_code == 422, over
    r = farmer_signup(client, mail, state=BAD)
    assert r.status_code == 201
    with SessionLocal() as db:
        assert [f.state for f in db.query(Farm).filter(Farm.user_id.is_not(None))] == ["Maharashtra"]


def test_the_profile_takes_none_either_and_still_saves_beside_an_old_one(client, mail):
    assert farmer_signup(client, mail).status_code == 201
    uid = client.get("/api/auth/me").json()["id"]
    assert client.patch("/api/auth/me/profile", json={"district": BAD}).status_code == 422
    assert client.patch("/api/auth/me/profile", json={"district": "Navapur Nagar", "state": BAD}).status_code == 422
    with SessionLocal() as db:   # saved before the rule: the form sends it back with the line that was edited
        p = db.get(FarmerProfile, uid)
        p.district = "Ward 5 Nagar"
        db.commit()
    r = client.patch("/api/auth/me/profile", json={"district": "Ward 5 Nagar", "total_land_acres": 4})
    assert r.status_code == 200


def test_another_field_takes_none_either(client, mail):
    assert farmer_signup(client, mail).status_code == 201
    field = {"farmer_name": "R", "crop": "rice", "sowing_date": SOWN, "lat": 21.2, "lon": 79.7, "area_acres": 1,
             "district": "Bhandara"}
    for over in ({"district": BAD}, {"variety": BAD}, {"variety": "J" * 81}, {"soil": "x" * 41},
                 {"district": "Navapur Nagar", "state": BAD}):
        assert client.post("/api/farms", json=field | over).status_code == 422, over
    said = client.post("/api/farms", json=field | {"variety": BAD, "lang": "mr"}).json()["detail"]
    assert said == names.BAD_VARIETY["mr"]
    made = client.post("/api/farms", json=field | {"state": BAD, "variety": " MTU 1010 "})
    assert made.status_code == 201 and made.json()["variety"] == "MTU 1010"
    with SessionLocal() as db:
        assert db.get(Farm, made.json()["id"]).state == "Maharashtra"
    assert client.post(f"/api/farms/{made.json()['id']}/sow",
                       json={"crop": "rice", "sowing_date": SOWN, "variety": BAD}).status_code == 422
