# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Holes found in the security review, each pinned shut.

Every test here failed against the code before its fix. They sit together so
that the next person to loosen one of these rules finds out which promise to a
farmer they are breaking, in that promise's own words.
"""

from __future__ import annotations

import threading
import time
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import clock
from app.db import SessionLocal
from app.main import app
from app.models import Case, ExpertProfile, Farm, Problem, User
from app import config
from tests.test_auth import (_expert, client, code_of, expert_signup, farmer_signup, login,  # noqa: F401
                             mail)  # fixtures

SOWN = clock.today() - timedelta(days=40)


def _real_farm(name="Ramesh Patil", district="Bhandara", lat=21.38123, lon=79.73456, case_for=None,
               unplaced=False) -> int:
    """A real farmer's field, with a case on it when asked: on an officer's
    desk (`case_for`), or not yet placed with anyone (`unplaced`)."""
    with SessionLocal() as db:
        farm = Farm(farmer_name=name, crop="rice", sowing_date=SOWN, district=district, village="Mohadi",
                    lat=lat, lon=lon, area_acres=2, is_demo=False)
        db.add(farm)
        db.flush()
        if case_for is not None or unplaced:
            p = Problem(farm_id=farm.id, status="open", target="rice_blast")
            db.add(p)
            db.flush()
            db.add(Case(problem_id=p.id, status="open", reason="BELOW_FLOOR", created_at=clock.now(),
                        assigned_to=case_for))
        db.commit()
        return farm.id


# --------------------------------------------------------------------------
# F01: the farm list is the farm's own door, read as a list
# --------------------------------------------------------------------------

def test_an_unverified_officer_lists_no_farms(client, mail):
    _expert(client, mail, verified=False)
    _real_farm()
    r = client.get("/api/farms")
    assert r.status_code == 200 and r.json() == []


def test_the_demo_officer_lists_no_real_farm(client):
    real = _real_farm()
    assert client.post("/api/auth/demo", json={"role": "expert"}).status_code == 200
    ids = [f["id"] for f in client.get("/api/farms").json()]
    assert real not in ids
    assert all(f["farmer_name"] != "Ramesh Patil" for f in client.get("/api/farms").json())


def test_an_officer_lists_the_farms_behind_their_own_desk_only(client, mail):
    uid = _expert(client, mail, verified=True, supervisor=False)
    mine = _real_farm("Mine", case_for=uid)
    open_case = _real_farm("Nobody's yet", unplaced=True)
    stranger = _real_farm("Stranger")
    ids = {f["id"] for f in client.get("/api/farms").json()}
    assert ids == {mine, open_case}
    assert stranger not in ids and 1 not in ids          # nor the fixture's demo field


def test_a_supervisor_lists_their_side_of_the_demo_line(client, mail):
    _expert(client, mail, verified=True, supervisor=True)
    real = _real_farm()
    ids = {f["id"] for f in client.get("/api/farms").json()}
    assert real in ids and 1 not in ids


# --------------------------------------------------------------------------
# F05: the spray check reads its farm from the body, and still asks the rule
# --------------------------------------------------------------------------

def test_an_unverified_officer_cannot_read_a_farms_diagnosis_through_the_spray_check(client, mail):
    _expert(client, mail, verified=False)
    farm = _real_farm(unplaced=True)
    body = {"farm_id": farm, "product": "Tricyclazole"}
    assert client.post("/api/labelcheck", json=body).status_code == 403
    assert client.post("/api/labelcheck/note", json=body).status_code == 403


def test_the_demo_officer_cannot_spray_check_a_real_field(client):
    farm = _real_farm(unplaced=True)
    client.post("/api/auth/demo", json={"role": "expert"})
    assert client.post("/api/labelcheck", json={"farm_id": farm, "product": "Tricyclazole"}).status_code == 403


def test_an_officer_with_the_case_may_still_spray_check(client, mail):
    uid = _expert(client, mail, verified=True, supervisor=False)
    farm = _real_farm(case_for=uid)
    r = client.post("/api/labelcheck", json={"farm_id": farm, "product": "Tricyclazole"})
    assert r.status_code == 200 and r.json()["target"] == "rice_blast"


# --------------------------------------------------------------------------
# F14: the shared demo accounts are read, not written
# --------------------------------------------------------------------------

def test_a_demo_visitor_cannot_rename_the_demo_farmer_for_the_next(client):
    client.post("/api/auth/demo", json={"role": "farmer"})
    r = client.patch("/api/auth/me/profile", json={"name": "Visitor One", "village": "MyVillage"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "demo_read_only"
    for pref in ({"email_pref": "off"}, {"sms_pref": "off"}, {"total_land_acres": 3}):
        assert client.patch("/api/auth/me/profile", json=pref).status_code == 403
    with TestClient(app) as judge:
        me = judge.post("/api/auth/demo", json={"role": "farmer"}).json()
        assert me["name"] == "Demo farmer" and me["profile"]["village"] == "Demo"


def test_a_demo_visitor_may_still_switch_the_language(client):
    client.post("/api/auth/demo", json={"role": "farmer"})
    r = client.patch("/api/auth/me/profile", json={"lang": "mr"})
    assert r.status_code == 200 and r.json()["lang"] == "mr"


def test_a_demo_visitor_cannot_put_an_email_on_the_demo_account(client, mail):
    client.post("/api/auth/demo", json={"role": "farmer"})
    r = client.post("/api/auth/me/email", json={"email": "visitor.one@example.com"})
    assert r.status_code == 403 and not mail
    r = client.post("/api/auth/me/email/verify", json={"challenge_id": "x" * 20, "code": "123456"})
    assert r.status_code == 403
    with SessionLocal() as db:
        demo = db.scalar(select(User).where(User.email == "demo-farmer@annrakshak.local"))
        assert demo is not None and demo.pending_email is None


def test_the_demo_officer_cannot_rewrite_their_shared_record(client):
    client.post("/api/auth/demo", json={"role": "expert"})
    assert client.patch("/api/auth/me/profile", json={"organisation": "Anything at all"}).status_code == 403
    assert client.patch("/api/auth/me/profile", json={"districts": ["Bhandara"]}).status_code == 403


def test_a_demo_already_written_on_is_put_back(client):
    """A demo account written to before the rule held is restored on the next press."""
    client.post("/api/auth/demo", json={"role": "farmer"})
    with SessionLocal() as db:
        demo = db.scalar(select(User).where(User.email == "demo-farmer@annrakshak.local"))
        demo.name, demo.pending_email = "Something rude", "x@example.com"
        db.commit()
    me = client.post("/api/auth/demo", json={"role": "farmer"}).json()
    assert me["name"] == "Demo farmer" and me["pending_email"] is None


# --------------------------------------------------------------------------
# F11: behind the proxy, the caller is read from the right of the header
# --------------------------------------------------------------------------

def _request(xff: str | None, peer="172.18.0.1"):
    from starlette.requests import Request

    headers = [(b"x-forwarded-for", xff.encode())] if xff is not None else []
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers, "client": (peer, 5000),
                    "query_string": b""})


def test_with_no_proxy_the_header_is_ignored(monkeypatch):
    from app import limits

    monkeypatch.setattr(config, "TRUST_PROXY", 0)
    assert limits.client_ip(_request("1.2.3.4")) == "172.18.0.1"


def test_behind_one_proxy_the_address_it_wrote_is_believed_not_the_callers(monkeypatch):
    """The leftmost entry is whatever the caller typed; the proxy appends the
    address it really saw to the right. Reading the left gave anyone a fresh
    identity, and a fresh allowance of sign-in codes, on every request."""
    from app import limits

    monkeypatch.setattr(config, "TRUST_PROXY", 1)
    assert limits.client_ip(_request("1.2.3.4, 10.0.0.9")) == "10.0.0.9"
    assert limits.client_ip(_request("9.9.9.9, 8.8.8.8, 10.0.0.9")) == "10.0.0.9"
    assert limits.client_ip(_request("10.0.0.9")) == "10.0.0.9"
    # A proxy that wrote nothing leaves the peer, never a guess.
    assert limits.client_ip(_request(None)) == "172.18.0.1"


def test_two_proxies_count_two_hops_in(monkeypatch):
    from app import limits

    monkeypatch.setattr(config, "TRUST_PROXY", 2)
    assert limits.client_ip(_request("6.6.6.6, 10.0.0.9, 192.168.1.5")) == "10.0.0.9"


def test_a_signed_in_caller_is_counted_as_themselves(client, mail):
    """A village on one mobile network shares an address; a limit for one
    person is kept per account wherever the account is known."""
    from app import limits

    uid = _expert(client, mail, verified=True)
    req = _request(None)
    with SessionLocal() as db:
        req.state.ar_user = db.get(User, uid)
    assert limits.caller(req) == f"user:{uid}"
    assert limits.caller(_request(None)) == "ip:172.18.0.1"


# --------------------------------------------------------------------------
# F57: translation is a paid call and is counted like one
# --------------------------------------------------------------------------

def test_translation_is_rate_limited_per_account(client, mail, monkeypatch):
    from app import cache, voice

    monkeypatch.setattr(cache, "_counts", {})
    monkeypatch.setattr(voice, "translate", lambda text, source, target: text.upper())
    _expert(client, mail, verified=True)
    body = {"text": "pani", "source": "mr", "target": "en"}
    for _ in range(voice.TRANSLATE_PER_MINUTE):
        assert client.post("/api/voice/translate", json=body).status_code == 200
    assert client.post("/api/voice/translate", json=body).status_code == 429


# --------------------------------------------------------------------------
# F170: wrong codes are counted across codes, for a day — against the guesser
# --------------------------------------------------------------------------

GUESSER, OWNER = "203.0.113.9", "198.51.100.7"


def _wrong_tries(c, mail, identifier: str, n: int) -> list:
    """Type `n` wrong codes at the login for `identifier`, a fresh code each
    time one runs out of tries, as somebody working through guesses would."""
    out, cid, left, wrong = [], None, 0, ""
    for _ in range(n):
        if left == 0:
            r = c.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": identifier})
            if r.status_code != 200:
                return [*out, r]
            cid, left = r.json()["challenge_id"], config.OTP_MAX_ATTEMPTS
            wrong = "000000" if code_of(mail) != "000000" else "111111"
        out.append(c.post("/api/auth/login", json={"challenge_id": cid, "code": wrong, "role": "expert"}))
        left -= 1
    return out


def _officer_signed_out(client, mail, monkeypatch) -> str:
    """An officer's account to guess at, with each browser known by the
    address it calls from (one proxy in front, as deployed)."""
    monkeypatch.setattr(config, "TRUST_PROXY", 1)
    _expert(client, mail, verified=True, email="officer@kvk.org.in")
    client.post("/api/auth/logout")
    return "officer@kvk.org.in"


def _browser(ip: str) -> TestClient:
    return TestClient(app, headers={"x-forwarded-for": ip})


def test_a_guessers_wrong_codes_make_the_guesser_wait_and_tell_the_owner(client, mail, monkeypatch):
    """Five tries a code and five codes a quarter hour was 2,400 guesses a day
    at one officer's account. Now one device gets ten, then waits."""
    who = _officer_signed_out(client, mail, monkeypatch)
    with _browser(GUESSER) as guesser:
        tries = _wrong_tries(guesser, mail, who, config.OTP_WRONG_PER_DEVICE)
        assert all(r.status_code == 400 for r in tries[:-1])
        assert tries[-1].status_code == 429 and "from here" in tries[-1].json()["detail"]
        alarm = [m for m in mail if m["to"] == who and "trying to sign in" in m["subject"]]
        assert len(alarm) == 1 and "Nobody got in" in alarm[0]["text"]
        sent = len(mail)
        r = guesser.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
        assert r.status_code == 429 and 0 < int(r.headers["retry-after"]) <= 20 * 60 and len(mail) == sent
    # Clearing cookies does not make a new guesser: the address is the same.
    with _browser(GUESSER) as fresh:
        r = fresh.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
        assert r.status_code == 429


def test_the_owner_signs_in_while_the_guesser_waits(client, mail, monkeypatch):
    """Anyone who knew a number could type fifteen wrong codes at it and keep
    its owner out for a day. The wait is the guesser's alone."""
    who = _officer_signed_out(client, mail, monkeypatch)
    for place in (GUESSER, "203.0.113.10"):       # twenty wrong codes, from two places
        with _browser(place) as guesser:
            assert _wrong_tries(guesser, mail, who, config.OTP_WRONG_PER_DEVICE)[-1].status_code == 429
    with _browser(OWNER) as owner:
        assert login(owner, mail, who, role="expert").status_code == 200


def test_the_wait_grows_with_more_wrong_codes_and_is_never_a_days_ban():
    from app import auth

    now = auth.now()
    free = config.OTP_WRONG_PER_DEVICE
    first = auth._wait(free, free, now)
    assert abs(first - config.OTP_BACKOFF_MINUTES * 60) <= 1
    assert auth._wait(free - 1, free, now) == 0
    assert auth._wait(free + config.OTP_BACKOFF_STEP, free, now) > first        # it grows
    assert auth._wait(10_000, free, now) <= config.OTP_BACKOFF_MAX_HOURS * 3600   # and stops growing
    assert config.OTP_BACKOFF_MAX_HOURS < 24
    # A wait counts from the last wrong code: an old one has run out.
    assert auth._wait(free, free, now - timedelta(minutes=config.OTP_BACKOFF_MINUTES + 1)) == 0


def _wait_passes(minutes: int) -> None:
    """Move every code back `minutes`, as if that long had gone by."""
    from app.models import OtpChallenge

    with SessionLocal() as db:
        for ch in db.scalars(select(OtpChallenge)):
            ch.created_at -= timedelta(minutes=minutes)
            ch.expires_at -= timedelta(minutes=minutes)
        db.commit()


def test_a_guesser_whose_wait_ran_out_waits_again_after_each_wrong_code(client, mail, monkeypatch):
    """Past the day's allowance every wrong code earns a fresh wait, and the
    wait doubles every OTP_BACKOFF_STEP codes: one guess per wait, not a
    fresh handful."""
    who = _officer_signed_out(client, mail, monkeypatch)
    with _browser(GUESSER) as guesser:
        _wrong_tries(guesser, mail, who, config.OTP_WRONG_PER_DEVICE)
        for _ in range(config.OTP_BACKOFF_STEP):
            _wait_passes(config.OTP_BACKOFF_MINUTES + 6)
            tries = _wrong_tries(guesser, mail, who, 2)
            # The first is checked, is wrong, and starts the wait; the second is not checked.
            assert [r.status_code for r in tries] == [429, 429]
            r = guesser.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
            assert r.status_code == 429
        # Fifteen wrong codes: the wait has doubled.
        assert int(r.headers["retry-after"]) > config.OTP_BACKOFF_MINUTES * 60 + 60


def test_one_address_cannot_collect_more_codes_than_it_may_guess(client, mail, monkeypatch):
    """A guesser clearing cookies between requests collected five codes from
    one address while its count was still nought, then typed all twenty-five
    guesses. An address holds only as many live codes as its allowance covers,
    so its burst ends at the tenth wrong code as anyone's does."""
    from app.models import OtpChallenge

    who = _officer_signed_out(client, mail, monkeypatch)
    held, refused = [], None
    for _ in range(5):
        with _browser(GUESSER) as fresh:          # a new browser each time: no cookie carried over
            r = fresh.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
            if r.status_code == 200:
                held.append((r.json()["challenge_id"], dict(fresh.cookies)))
            else:
                refused = refused or r
    assert len(held) * config.OTP_MAX_ATTEMPTS == config.OTP_WRONG_PER_DEVICE
    assert refused is not None and refused.status_code == 429
    assert 0 < int(refused.headers["retry-after"]) <= config.OTP_TTL_MINUTES * 60    # until one runs out
    wrong = "000000" if code_of(mail) != "000000" else "111111"
    with _browser(GUESSER) as guesser:
        for cid, cookies in held:
            guesser.cookies.clear()
            guesser.cookies.update(cookies)
            for _ in range(config.OTP_MAX_ATTEMPTS + 1):
                r = guesser.post("/api/auth/login", json={"challenge_id": cid, "code": wrong, "role": "expert"})
                assert r.status_code in (400, 429)
        guesser.cookies.clear()
        r = guesser.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
        assert r.status_code == 429 and "from here" in r.json()["detail"]
        # Once the wait is over it is one code at a time, never a fresh handful.
        _wait_passes(config.OTP_BACKOFF_MINUTES + 6)
        assert guesser.post("/api/auth/otp", json={"role": "expert", "purpose": "login",
                                                   "identifier": who}).status_code == 200
        guesser.cookies.clear()
        assert guesser.post("/api/auth/otp", json={"role": "expert", "purpose": "login",
                                                   "identifier": who}).status_code == 429
    with SessionLocal() as db:
        assert sum(db.scalars(select(OtpChallenge.attempts).where(OtpChallenge.purpose == "login"))) \
            == config.OTP_WRONG_PER_DEVICE


def test_a_guesser_on_the_same_network_does_not_stop_the_owners_code(client, mail, monkeypatch):
    """A village on one mobile network shares one address. The address waits
    for the guesser's wrong codes, but the code on the owner's own screen was
    issued to the owner's own browser, and is taken from it -- on a phone that
    never signed in here before, too."""
    from app import auth
    from app.models import OtpChallenge

    who = _officer_signed_out(client, mail, monkeypatch)
    with _browser(GUESSER) as owner:
        r = owner.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
        mine = {"challenge_id": r.json()["challenge_id"], "code": code_of(mail), "role": "expert"}
        with SessionLocal() as db:          # a neighbour's ten wrong codes, from the same address
            for i in range(2):
                db.add(OtpChallenge(public_id=f"neighbour-{i}", channel="email", destination=who, purpose="login",
                                    role="expert", code_hash="x" * 64, salt="s", attempts=config.OTP_MAX_ATTEMPTS,
                                    created_at=auth.now(), expires_at=auth.now() + timedelta(minutes=5),
                                    holder_hash="n" * 64, asked_from=auth._place_hash(GUESSER)))
            db.commit()
        with _browser(GUESSER) as another:      # the address is waiting ...
            r = another.post("/api/auth/login", json=mine)
            assert r.status_code == 429 and "from here" in r.json()["detail"]
        typo = mine | {"code": "000000" if mine["code"] != "000000" else "111111"}
        assert owner.post("/api/auth/login", json=typo).status_code == 400     # ... the owner may even mistype
        assert owner.post("/api/auth/login", json=mine).status_code == 200


def test_dropping_a_cookie_does_not_give_a_known_browser_a_fresh_count(client, mail, monkeypatch):
    """A browser the owner had signed in on was counted by its holder cookie
    alone, so whoever had that phone could drop the one cookie, keep the other
    and guess for ever: ten more wrong codes each time."""
    from app import auth

    who = _officer_signed_out(client, mail, monkeypatch)
    with _browser(OWNER) as phone:
        assert login(phone, mail, who, role="expert").status_code == 200
        phone.cookies.delete(auth.COOKIE)                    # the session ran out; the phone changed hands
        for _ in range(config.OTP_WRONG_PER_DEVICE // config.OTP_MAX_ATTEMPTS):
            phone.cookies.delete(auth.OTP_HOLDER_COOKIE)
            _wrong_tries(phone, mail, who, config.OTP_MAX_ATTEMPTS)
        phone.cookies.delete(auth.OTP_HOLDER_COOKIE)
        assert phone.cookies.get(auth.KNOWN_DEVICE_COOKIE)
        r = phone.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
        assert r.status_code == 429 and "from here" in r.json()["detail"]
    with _browser("198.51.100.77") as owner:                 # and the owner, elsewhere, does not wait for it
        assert login(owner, mail, who, role="expert").status_code == 200


def _together(calls: list) -> list:
    """Every call started at the same moment, each on a thread of its own."""
    from concurrent.futures import ThreadPoolExecutor

    start = threading.Barrier(len(calls), timeout=30)

    def run(call):
        start.wait()
        return call()

    with ThreadPoolExecutor(len(calls)) as pool:
        return [f.result() for f in [pool.submit(run, call) for call in calls]]


def _slow_to_decide(monkeypatch, pause: float = 0.02) -> None:
    """A pause between counting the day's codes and writing the next one, long
    enough for requests sent together to all be in it."""
    from app import auth

    real = auth._tally
    monkeypatch.setattr(auth, "_tally", lambda *a: (real(*a), time.sleep(pause))[0])


def test_tries_sent_together_are_each_counted(client, mail, monkeypatch):
    """The count was read, raised by one and written back, so a burst of
    guesses that all read the same count was one try."""
    from app.models import OtpChallenge

    who = _officer_signed_out(client, mail, monkeypatch)
    _slow_to_decide(monkeypatch)
    with _browser(OWNER) as owner:
        r = owner.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
        cid, code = r.json()["challenge_id"], code_of(mail)
        wrong = {"challenge_id": cid, "code": "000000" if code != "000000" else "111111", "role": "expert"}
        out = _together([lambda: owner.post("/api/auth/login", json=wrong)] * 12)
        assert sum(r.status_code == 400 and "tries left" in r.text for r in out) == config.OTP_MAX_ATTEMPTS - 1
        r = owner.post("/api/auth/login", json=wrong | {"code": code})
        assert r.status_code == 429 and "Too many wrong tries" in r.json()["detail"]
        with SessionLocal() as db:
            assert db.scalar(select(OtpChallenge.attempts).where(OtpChallenge.public_id == cid)) \
                == config.OTP_MAX_ATTEMPTS
        # One right code sent twice at once signs in once.
        r = owner.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
        right = {"challenge_id": r.json()["challenge_id"], "code": code_of(mail), "role": "expert"}
        out = _together([lambda: owner.post("/api/auth/login", json=right)] * 4)
        assert sorted(r.status_code for r in out) == [200, 400, 400, 400]


def test_codes_asked_for_together_are_one_code(client, mail, monkeypatch):
    """Requests sent together all saw no code sent yet, so each passed the wait
    between two codes and the number of codes one address may hold."""
    from app.models import OtpChallenge

    who = _officer_signed_out(client, mail, monkeypatch)
    _slow_to_decide(monkeypatch)
    ask = {"role": "expert", "purpose": "login", "identifier": who}

    def at_once(places: list[str]) -> list[int]:
        """Each from a browser with no cookie, so none is handed another's code."""
        return sorted(r.status_code for r in _together(
            [lambda ip=ip: _browser(ip).post("/api/auth/otp", json=ask) for ip in places]))

    # One address: only as many codes as its ten wrong tries cover.
    assert at_once([GUESSER] * 8) == [200] * 2 + [429] * 6
    with SessionLocal() as db:
        db.query(OtpChallenge).delete()
        db.commit()
    # Many addresses: one code, and the rest wait for the next.
    monkeypatch.setattr(config, "OTP_RESEND_SECONDS", 30)
    sent = len(mail)
    assert at_once([f"203.0.113.{100 + i}" for i in range(8)]) == [200] + [429] * 7
    assert len(mail) == sent + 1


def test_the_days_wrong_codes_cannot_be_passed_by_typing_them_together(client, mail, monkeypatch):
    """Forty tries on codes collected at four addresses, typed at once from
    eight others: each looked at the day's count before any had added to it."""
    from app.models import OtpChallenge

    who = _officer_signed_out(client, mail, monkeypatch)
    ask = {"role": "expert", "purpose": "login", "identifier": who}
    held = [r.json()["challenge_id"] for i in range(4) for _ in range(2)
            for r in [_browser(f"203.0.113.{100 + i}").post("/api/auth/otp", json=ask)]]
    # The per-device wait is another rule; this is the limit behind it.
    monkeypatch.setattr(config, "OTP_WRONG_PER_DEVICE", 1000)
    _slow_to_decide(monkeypatch, 0.005)
    _together([lambda i=i, cid=cid: _browser(f"198.51.100.{100 + i}").post(
        "/api/auth/login", json={"challenge_id": cid, "code": "not it", "role": "expert"})
        for i, cid in enumerate(held) for _ in range(config.OTP_MAX_ATTEMPTS)])
    with SessionLocal() as db:
        assert sum(db.scalars(select(OtpChallenge.attempts).where(OtpChallenge.purpose == "login"))) \
            == config.OTP_WRONG_PER_DAY


def test_codes_collected_under_one_cookie_are_not_fresh_guesses_somewhere_else(client, mail, monkeypatch):
    """One browser kept every code it asked for, and they were not counted
    against it when it asked for more, on the understanding that its tries
    would be. Typed without its cookie, from another address, they were
    counted against nobody but the whole day."""
    who = _officer_signed_out(client, mail, monkeypatch)
    ask = {"role": "expert", "purpose": "login", "identifier": who}
    typed = []
    with _browser(GUESSER) as collector:
        for _ in range(3):
            first = collector.post("/api/auth/otp", json=ask)
            again = collector.post("/api/auth/otp", json=ask)
            if first.status_code != 200:
                break
            if again.status_code == 200:         # the code before it is over, tries and all
                r = _browser("198.51.100.50").post("/api/auth/login", json={
                    "challenge_id": first.json()["challenge_id"], "code": "not it", "role": "expert"})
                assert r.status_code == 400 and "expired" in r.json()["detail"]
            typed += [_browser("198.51.100.50").post("/api/auth/login", json={
                "challenge_id": again.json()["challenge_id"], "code": "not it", "role": "expert"})
                for _ in range(config.OTP_MAX_ATTEMPTS)]
    assert len(typed) == config.OTP_WRONG_PER_DEVICE
    assert [r.status_code for r in typed[:-1]].count(429) == 0 and typed[-1].status_code == 429
    assert first.status_code == 429                                  # and the collector gets no more


def test_a_code_held_by_a_device_that_must_wait_is_not_taken_anywhere_else(client, mail, monkeypatch):
    """A code collected before the wait began, typed by a browser with a clean
    count of its own: the wait is the collector's, and goes where its codes go."""
    who = _officer_signed_out(client, mail, monkeypatch)
    ask = {"role": "expert", "purpose": "login", "identifier": who}
    kept = _browser(GUESSER).post("/api/auth/otp", json=ask).json()["challenge_id"]
    kept_code = code_of(mail)
    other = _browser(GUESSER).post("/api/auth/otp", json=ask).json()["challenge_id"]
    monkeypatch.setattr(config, "OTP_WRONG_PER_DEVICE", config.OTP_MAX_ATTEMPTS)
    for i in range(config.OTP_MAX_ATTEMPTS):
        _browser(f"198.51.100.{60 + i}").post("/api/auth/login", json={
            "challenge_id": other, "code": "not it", "role": "expert"})
    r = _browser("198.51.100.99").post("/api/auth/login", json={
        "challenge_id": kept, "code": kept_code, "role": "expert"})
    assert r.status_code == 429


def test_a_message_that_did_not_go_leaves_the_earlier_code_working(client, mail, monkeypatch):
    """The code before it ends when the new one has been sent, not when it is
    asked for: a mail server that is down must not take the good code away."""
    from app.models import OtpChallenge
    from app.routers import auth as auth_router

    who = _officer_signed_out(client, mail, monkeypatch)
    ask = {"role": "expert", "purpose": "login", "identifier": who}
    with _browser(OWNER) as owner:
        first = {"challenge_id": owner.post("/api/auth/otp", json=ask).json()["challenge_id"],
                 "code": code_of(mail), "role": "expert"}
        with monkeypatch.context() as down:
            down.setattr(auth_router.mailer, "send", lambda *a, **k: ("failed", "SMTPException"))
            assert owner.post("/api/auth/otp", json=ask).status_code == 502
        with SessionLocal() as db:
            assert db.scalar(select(func.count(OtpChallenge.id)).where(OtpChallenge.purpose == "login")) == 1
        assert owner.post("/api/auth/login", json=first).status_code == 200


def test_a_stranger_asking_for_codes_does_not_use_up_the_owners(client, mail, monkeypatch):
    """Five codes a quarter hour for one number, whoever asked: a stranger who
    knew it could spend them and leave its owner without one."""
    from app import auth, cache, limits
    from app.routers import auth as auth_router

    monkeypatch.setattr(cache, "_counts", {})
    monkeypatch.setattr(auth_router, "limit", limits.limit)      # the fixture stands it down
    who = _officer_signed_out(client, mail, monkeypatch)
    with _browser(OWNER) as owner:
        assert login(owner, mail, who, role="expert").status_code == 200
        owner.cookies.delete(auth.COOKIE)
        asks = []
        for i in range(6):
            with _browser(f"203.0.113.{60 + i}") as stranger:
                asks.append(stranger.post("/api/auth/otp", json={"role": "expert", "purpose": "login",
                                                                 "identifier": who}).status_code)
        assert asks[-1] == 429
        assert login(owner, mail, who, role="expert").status_code == 200


def test_logging_out_forgets_the_browser_but_leaving_the_demo_does_not(client, mail, monkeypatch):
    """The mark outlived the log-out by months, on exactly the shared phone or
    office computer a person logs out of."""
    from app import auth

    who = _officer_signed_out(client, mail, monkeypatch)
    with _browser(OWNER) as owner:
        assert login(owner, mail, who, role="expert").status_code == 200
        mark = owner.cookies.get(auth.KNOWN_DEVICE_COOKIE)
        # A look at the demo on the same phone, and out of it again.
        assert owner.post("/api/auth/demo", json={"role": "farmer"}).status_code == 200
        owner.post("/api/auth/logout")
        assert owner.cookies.get(auth.KNOWN_DEVICE_COOKIE) == mark
        with SessionLocal() as db:
            assert auth.known_device(db, who, mark)
        assert login(owner, mail, who, role="expert").status_code == 200
        owner.post("/api/auth/logout")
        assert owner.cookies.get(auth.KNOWN_DEVICE_COOKIE) is None
        with SessionLocal() as db:
            assert not auth.known_device(db, who, mark)


def test_a_returning_owner_gets_a_code_while_many_places_guess(client, mail, monkeypatch):
    """Three addresses typing ten wrong codes each slowed new codes for the
    number to everyone, its owner included, for hours as they rotated. The
    browser the owner has signed in on before is not slowed."""
    from app import auth

    who = _officer_signed_out(client, mail, monkeypatch)
    with _browser(OWNER) as owner:
        assert login(owner, mail, who, role="expert").status_code == 200
        owner.cookies.delete(auth.COOKIE)         # the day's session ran out; nobody logged out
        places = -(-config.OTP_WRONG_PER_DAY // config.OTP_WRONG_PER_DEVICE)
        for i in range(places):
            with _browser(f"203.0.113.{40 + i}") as guesser:
                _wrong_tries(guesser, mail, who, config.OTP_WRONG_PER_DEVICE)
        with _browser("198.51.100.99") as stranger:   # a browser that never signed in here is slowed
            r = stranger.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
            assert r.status_code == 429 and "slowed down" in r.json()["detail"]
        assert login(owner, mail, who, role="expert").status_code == 200


def test_a_known_browser_cookie_is_the_owners_only(client, mail, monkeypatch):
    """The mark lets a browser past the slowdown on one account; it says
    nothing about any other, and a made-up one is nobody's."""
    from app import auth
    from app.models import User

    who = _officer_signed_out(client, mail, monkeypatch)
    with _browser(OWNER) as owner:
        login(owner, mail, who, role="expert")
        token = owner.cookies.get(auth.KNOWN_DEVICE_COOKIE)
    assert token
    farmer_signup(client, mail, phone="9876500077", email="someone.else@example.com")
    with SessionLocal() as db:
        assert auth.known_device(db, who, token)
        assert not auth.known_device(db, "someone.else@example.com", token)
        assert not auth.known_device(db, who, "made-up")
        demo = db.scalar(select(User).where(User.is_demo.is_(True)))
        assert demo is None or not auth.known_device(db, demo.email, token)


def test_under_attack_from_many_places_the_owners_own_code_still_works(client, mail, monkeypatch):
    """Many guessers at once slow new codes for the number, and a code is then
    taken only from the browser it was sent for — which still lets the owner,
    holding the code on their own screen, straight in."""
    who = _officer_signed_out(client, mail, monkeypatch)
    with _browser(OWNER) as owner:
        r = owner.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
        mine = {"challenge_id": r.json()["challenge_id"], "code": code_of(mail), "role": "expert"}
        places = -(-config.OTP_WRONG_PER_DAY // config.OTP_WRONG_PER_DEVICE)
        for i in range(places):
            with _browser(f"203.0.113.{20 + i}") as guesser:
                _wrong_tries(guesser, mail, who, config.OTP_WRONG_PER_DEVICE)
        with _browser("203.0.113.99") as another:
            r = another.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
            assert r.status_code == 429 and "slowed down" in r.json()["detail"]
            # The owner's challenge, typed from somewhere else, is not taken.
            assert another.post("/api/auth/login", json=mine).status_code == 400
        assert owner.post("/api/auth/login", json=mine).status_code == 200


# --------------------------------------------------------------------------
# F51: Darpan finds a farmer only among the fields the officer may open
# --------------------------------------------------------------------------

def test_darpan_does_not_find_a_farmer_off_the_officers_desk(client, mail):
    uid = _expert(client, mail, verified=True, supervisor=False)
    mine = _real_farm("Sunita Mine", case_for=uid)
    _real_farm("Ramesh Patil", district="Latur")
    out = client.post("/api/darpan/ask", json={"text": "find ramesh"}).json()
    assert out["intent"] == "farm"
    assert "Ramesh" not in " ".join(out["lines"]) and not any("/officer/farm/" in g["to"] for g in out["go"])
    out = client.post("/api/darpan/ask", json={"text": "find sunita"}).json()
    assert "Sunita Mine" in " ".join(out["lines"])
    assert out["go"][0]["to"] == f"/officer/farm/{mine}"


# --------------------------------------------------------------------------
# F53: an officer asking to be erased is told who closes the account
# --------------------------------------------------------------------------

def test_an_officer_who_erases_their_account_leaves_no_key_and_no_way_back(client, mail):
    """The person goes and the official record stays (erasure.close_officer).
    A trap key they made and a browser's right to sign in go with them, and the
    office's log says it happened without their address in the line."""
    from app.models import FarmDevice, KnownDevice, OfficerAction, OwnBrowser

    uid = _expert(client, mail, verified=True)
    with SessionLocal() as db:
        assert db.query(OwnBrowser).filter_by(user_id=uid).count() == 1
        address = db.get(User, uid).email
        trap = FarmDevice(farm_id=_real_farm(), label="Trap", kind="trap", token_hash="t" * 64,
                          token_prefix="ark_test", created_by=uid)
        db.add(trap)
        db.commit()
        trap_id = trap.id
    r = client.post("/api/auth/me/erase", json={"confirm": "DELETE"})
    assert r.status_code == 200 and "kept_as_official_record" in r.json()
    with SessionLocal() as db:
        gone = db.get(User, uid)
        assert gone.name == "(erased)" and gone.email is None and db.get(ExpertProfile, uid) is None
        assert not db.query(OwnBrowser).filter_by(user_id=uid).count()
        assert not db.query(KnownDevice).filter_by(user_id=uid).count()
        line = db.query(OfficerAction).filter_by(action="close_officer", subject_id=uid).one()
        assert address not in str(line.detail) and line.actor_id is None
        # Nor does closing write their name down again, as a badge taken back.
        lines = db.query(OfficerAction).all()
        assert sorted(x.action for x in lines) == ["close_officer", "device_ended"]
        assert db.get(FarmDevice, trap_id).revoked_at is not None
        assert not any("New Officer" in str(x.detail) for x in lines)
    assert client.get("/api/auth/me").status_code == 401


# --------------------------------------------------------------------------
# F58: every response says it may not be framed, sniffed or scripted from afar
# --------------------------------------------------------------------------

def test_every_response_carries_the_security_headers(client):
    for path in ("/health", "/api/farms", "/no/such/page"):
        r = client.get(path)
        csp = r.headers.get("content-security-policy", "")
        assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp, path
        assert "script-src 'self' https://challenges.cloudflare.com" in csp
        assert "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"


def test_hsts_only_once_the_site_is_on_https(monkeypatch):
    from app import headers

    monkeypatch.setattr(config, "COOKIE_SECURE", False)
    assert "Strict-Transport-Security" not in headers.headers_for("annrakshak.in")
    monkeypatch.setattr(config, "COOKIE_SECURE", True)
    out = headers.headers_for("annrakshak.in")
    assert out["Strict-Transport-Security"].startswith("max-age=")
    # The live walk's socket is named for its own host, over TLS once on HTTPS.
    assert "wss://annrakshak.in" in out["Content-Security-Policy"]


def test_every_outside_address_the_pages_ask_is_allowed_by_the_policy():
    """The place-name lookup was blocked in production and nowhere else: Vite
    serves the page without this header, and the refusal is silent."""
    import re
    from pathlib import Path

    from app import headers

    src = Path(__file__).resolve().parents[2] / "frontend" / "landing" / "src"
    asked = set()
    for f in src.rglob("*.ts*"):
        if ".test." in f.name:
            continue
        text = f.read_text(encoding="utf-8")
        if "fetch(" not in text:
            continue   # a link to open, not an address the page asks
        named = dict(re.findall(r"const (\w+) = ['\"](https://[^/'\"]+)", text))
        asked |= {u for n, u in named.items() if re.search(rf"\$\{{{n}\}}|fetch\({n}", text)}
        asked |= set(re.findall(r"fetch\([`'\"](https://[^/`'\"]+)", text))
    allowed = next(d for d in headers.policy("annrakshak.in").split("; ") if d.startswith("connect-src"))
    assert "https://api.bigdatacloud.net" in asked, "the search found nothing to check"
    assert not [u for u in asked if u not in allowed.split()]


def test_a_forged_host_header_cannot_write_into_the_policy():
    from app import headers

    csp = headers.policy("evil.test; script-src *")
    assert "evil.test" not in csp and "script-src *" not in csp


def test_only_the_exact_api_pages_get_a_looser_policy_and_only_while_mounted(client, monkeypatch):
    from app import headers

    monkeypatch.setattr(config, "PUBLIC_DOCS", True)
    for path in ("/docs", "/docs/oauth2-redirect", "/redoc"):
        csp = headers.headers_for("annrakshak.in", path)["Content-Security-Policy"]
        assert "https://cdn.jsdelivr.net" in csp and "frame-ancestors 'none'" in csp, path
    # A look-alike path is the app's own page (the SPA catch-all) and is never
    # left without a policy or given the CDN's scripts.
    for path in ("/docs-x", "/docsx", "/redoc/evil", "/docs/", "/redocx"):
        csp = headers.headers_for("annrakshak.in", path)["Content-Security-Policy"]
        assert csp == headers.policy("annrakshak.in"), path
    r = client.get("/docs-x")
    assert "unsafe-inline" not in r.headers["content-security-policy"].split("script-src")[1].split(";")[0]
    # With the API pages switched off there is nothing to relax for.
    monkeypatch.setattr(config, "PUBLIC_DOCS", False)
    assert headers.headers_for("annrakshak.in", "/docs")["Content-Security-Policy"] == headers.policy("annrakshak.in")


# --------------------------------------------------------------------------
# F59: reading a field is not writing to it
# --------------------------------------------------------------------------

def _notice(farm_id: int) -> int:
    from app.models import Notice

    with SessionLocal() as db:
        n = Notice(farm_id=farm_id, rule="heavy_rain", severity="warning", category="rain",
                   dedupe_key=f"rain-{farm_id}", values={}, created_at=clock.now(),
                   valid_until=clock.now() + timedelta(days=2))
        db.add(n)
        db.commit()
        return n.id


def _shared_demo_farm() -> int:
    with SessionLocal() as db:
        return db.scalar(select(Farm.id).where(Farm.is_demo.is_(True), Farm.user_id.is_(None)).limit(1))


def test_an_officer_reading_a_field_does_not_mark_its_warnings_read(client, mail):
    """The badge on the farmer's phone is the farmer's: an officer opening the
    field used to clear it before the farmer had seen the warning."""
    from app.models import Notice

    uid = _expert(client, mail, verified=True)
    farm = _real_farm(case_for=uid)
    nid = _notice(farm)
    assert client.get(f"/api/farms/{farm}").status_code == 200        # may read the field
    assert client.post(f"/api/farms/{farm}/notices/read", json={}).status_code in (403, 404)
    with SessionLocal() as db:
        assert db.get(Notice, nid).read_at is None


def test_a_demo_visitor_does_not_mark_the_shared_fields_warnings_read(client):
    client.post("/api/auth/demo", json={"role": "farmer"})
    farm = _shared_demo_farm()
    _notice(farm)
    r = client.post(f"/api/farms/{farm}/notices/read", json={})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "demo_read_only"


def test_the_farmer_marks_their_own_warnings_read_in_india_time(client, mail):
    from app import clock
    from app.models import Notice

    assert farmer_signup(client, mail).status_code == 201
    farm = client.get("/api/farms").json()[0]["id"]
    nid = _notice(farm)
    assert client.post(f"/api/farms/{farm}/notices/read", json={}).json() == {"marked": 1}
    with SessionLocal() as db:
        read_at = db.get(Notice, nid).read_at
    assert abs((read_at - clock.now()).total_seconds()) < 120


def test_a_demo_visitor_cannot_rescore_the_shared_fields(client):
    client.post("/api/auth/demo", json={"role": "farmer"})
    r = client.post(f"/api/farms/{_shared_demo_farm()}/risk/run")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "demo_read_only"


def test_rescoring_a_field_is_bounded_per_hour(client, mail, monkeypatch):
    from app import cache, services
    from app.routers import farmer

    monkeypatch.setattr(cache, "_counts", {})
    monkeypatch.setattr(services, "run_risk", lambda db, kb, farm: {"issued": []})
    assert farmer_signup(client, mail).status_code == 201
    farm = client.get("/api/farms").json()[0]["id"]
    for _ in range(farmer.RISK_RUNS_PER_HOUR):
        assert client.post(f"/api/farms/{farm}/risk/run").status_code == 200
    assert client.post(f"/api/farms/{farm}/risk/run").status_code == 429


def test_an_officer_cannot_file_a_walk_on_a_farmers_field(client, mail):
    """A walk is saved as the farmer's own look at the field; an officer may
    open the field, but a walk of theirs would be filed in the farmer's name."""
    from starlette.websockets import WebSocketDisconnect
    import pytest

    uid = _expert(client, mail, verified=True)
    farm = _real_farm(case_for=uid)
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(f"/api/live/{farm}"):
        pass


# --------------------------------------------------------------------------
# F172: the walk's socket is checked at the handshake, Origin included
# --------------------------------------------------------------------------

def test_a_signed_out_socket_is_refused_before_it_is_accepted(client, mail):
    from starlette.websockets import WebSocketDisconnect
    import pytest

    assert farmer_signup(client, mail).status_code == 201
    farm = client.get("/api/farms").json()[0]["id"]
    client.post("/api/auth/logout")
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(f"/api/live/{farm}"):
        pass
    assert refused.value.code == 1008


def test_another_sites_page_cannot_open_a_farmers_walk(client, mail, monkeypatch):
    from starlette.websockets import WebSocketDisconnect
    import pytest

    assert farmer_signup(client, mail).status_code == 201
    farm = client.get("/api/farms").json()[0]["id"]
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(
            f"/api/live/{farm}", headers={"origin": "https://evil.test"}):
        pass
    assert refused.value.code == 1008
    # The app's own page, at the host it was served from, is let in.
    with client.websocket_connect(f"/api/live/{farm}", headers={"origin": "http://testserver"}) as ws:
        ws.send_json({"type": "start", "lang": "en"})
        assert ws.receive_json()["type"] == "ready"
    # And the configured public address, from a different host name.
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "https://annrakshak.in")
    with client.websocket_connect(f"/api/live/{farm}", headers={"origin": "https://annrakshak.in"}) as ws:
        ws.send_json({"type": "start", "lang": "en"})
        assert ws.receive_json()["type"] == "ready"


def test_off_production_a_dev_server_on_this_machine_is_the_app(monkeypatch):
    from app.routers import live

    monkeypatch.setattr(config, "PUBLIC_APP_URL", "https://annrakshak.in")
    monkeypatch.setattr(config, "PROD", False)
    assert live._own_origin("http://localhost:5174")
    assert not live._own_origin("http://localhost.evil.test")
    monkeypatch.setattr(config, "PROD", True)
    assert not live._own_origin("http://localhost:5174")


# --------------------------------------------------------------------------
# F180: what a request may ask for is bounded where it is read
# --------------------------------------------------------------------------

def test_a_negative_or_huge_notice_limit_is_refused(client, mail):
    assert farmer_signup(client, mail).status_code == 201
    farm = client.get("/api/farms").json()[0]["id"]
    assert client.get(f"/api/farms/{farm}/notices?limit=-1").status_code == 422
    assert client.get(f"/api/farms/{farm}/notices?limit=5000").status_code == 422
    assert client.get(f"/api/farms/{farm}/notices?limit=10").status_code == 200


def test_a_sensor_batch_is_bounded(client, mail):
    from app.routers import farmer

    assert farmer_signup(client, mail).status_code == 201
    farm = client.get("/api/farms").json()[0]["id"]
    day = {"on": clock.today().isoformat(), "rh_max": 80}
    too_many = [day] * (farmer.MAX_SENSOR_READINGS + 1)
    assert client.post(f"/api/farms/{farm}/sensor", json=too_many).status_code == 422
    assert client.post(f"/api/farms/{farm}/sensor", json=[day]).status_code == 201


# --------------------------------------------------------------------------
# F01 (review): a supervisor's farm list is their districts, not the state
# --------------------------------------------------------------------------

def test_a_supervisor_lists_their_districts_and_their_queue_not_the_state(client, mail):
    _expert(client, mail, verified=True, supervisor=True)         # covers Bhandara
    home = _real_farm()
    away = _real_farm("Far Away", district="Latur")
    queued = _real_farm("Case In Latur", district="Latur", unplaced=True)
    ids = {f["id"] for f in client.get("/api/farms").json()}
    assert home in ids and queued in ids
    assert away not in ids
    assert client.get(f"/api/farms/{away}").status_code in (403, 404)


# --------------------------------------------------------------------------
# Review: a shared demo account is many visitors, counted per session
# --------------------------------------------------------------------------

def test_two_demo_sessions_do_not_share_one_allowance(client, monkeypatch):
    """Every judge pressing "demo farmer" is the same row; counted per account,
    one visitor's loop on Krishi starved every other demo tab in the room."""
    from app import cache

    monkeypatch.setattr(cache, "_counts", {})
    with TestClient(app) as one, TestClient(app) as two:
        one.post("/api/auth/demo", json={"role": "farmer"})
        two.post("/api/auth/demo", json={"role": "farmer"})
        ask = {"text": "how do I sign up", "lang": "en"}
        codes = [one.post("/api/krishi/ask", json=ask).status_code for _ in range(16)]
        assert codes[:15] == [200] * 15 and codes[15] == 429
        assert two.post("/api/krishi/ask", json=ask).status_code == 200


def test_a_real_account_is_one_allowance_whatever_its_sessions(client, mail):
    from app import auth, limits

    uid = _expert(client, mail, verified=True)
    with SessionLocal() as db:
        user = db.get(User, uid)
        keys = set()
        for token in ("session-a", "session-b"):
            req = _request(None)
            req.state.ar_user = user
            req._cookies = {auth.COOKIE: token}
            keys.add(limits.caller(req))
    assert keys == {f"user:{uid}"}


def test_demo_sign_ins_are_limited_per_address(client, monkeypatch):
    """Each demo session is its own allowance, so a fresh session must not be
    free to make on every request."""
    from app import cache
    from app.routers import auth as auth_router
    from app.limits import limit

    monkeypatch.setattr(cache, "_counts", {})
    monkeypatch.setattr(auth_router, "limit", limit)          # the fixture switches it off
    codes = [client.post("/api/auth/demo", json={"role": "farmer"}).status_code
             for _ in range(config.DEMO_SIGNINS_PER_ADDRESS + 1)]
    assert codes[-1] == 429 and set(codes[:-1]) == {200}


# --------------------------------------------------------------------------
# Review: behind the demo's tunnel every caller is 127.0.0.1
# --------------------------------------------------------------------------

def _through_the_tunnel(asgi):
    """The app as the demo serves it: tunnel, then Vite, then this process, so
    every request arrives from this machine and no proxy is declared."""
    async def from_here(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "client": ("127.0.0.1", 51234)}
        await asgi(scope, receive, send)
    return from_here


def test_a_hall_of_judges_behind_the_tunnel_still_gets_the_demo(client, monkeypatch):
    """Thirty demo sign-ins per address was thirty for the whole audience
    when every visitor's address is the tunnel's, and a demo ends with its
    tab, so each judge's new tab spent one."""
    from app import cache
    from app.limits import limit
    from app.routers import auth as auth_router

    monkeypatch.setattr(cache, "_counts", {})
    monkeypatch.setattr(auth_router, "limit", limit)
    monkeypatch.setattr(config, "TRUST_PROXY", 0)
    codes = []
    for _ in range(config.DEMO_SIGNINS_PER_ADDRESS * 3):
        with TestClient(_through_the_tunnel(app)) as judge:      # a new tab: a new demo session
            codes.append(judge.post("/api/auth/demo", json={"role": "farmer"}).status_code)
    assert set(codes) == {200}
    # A script minting sessions still meets a ceiling, sized for a hall.
    with TestClient(_through_the_tunnel(app)) as script:
        codes = [script.post("/api/auth/demo", json={"role": "farmer"}).status_code
                 for _ in range(config.DEMO_SIGNINS_UNPLACED)]
    assert codes[-1] == 429


def test_one_guessers_wrong_codes_do_not_make_a_fresh_browser_wait_behind_the_tunnel(client, mail, monkeypatch):
    """The per-device wait matched on the address too, so behind the tunnel
    one guesser's wrong codes made every browser that asked for the number
    wait: the lock-out on the owner the per-device wait was built to end."""
    monkeypatch.setattr(config, "TRUST_PROXY", 0)
    _expert(client, mail, verified=True, email="officer@kvk.org.in")
    client.post("/api/auth/logout")
    who = "officer@kvk.org.in"
    with TestClient(_through_the_tunnel(app)) as guesser:
        assert _wrong_tries(guesser, mail, who, config.OTP_WRONG_PER_DEVICE)[-1].status_code == 429
        r = guesser.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
        assert r.status_code == 429                               # the guesser, by its cookie, still waits
    with TestClient(_through_the_tunnel(app)) as owner:            # a fresh browser, same 127.0.0.1
        assert login(owner, mail, who, role="expert").status_code == 200


def test_only_an_address_that_names_a_caller_is_counted_by(monkeypatch):
    from app import limits

    def seen_from(peer: str, hops: int, forwarded: str | None = None) -> str | None:
        monkeypatch.setattr(config, "TRUST_PROXY", hops)
        return limits.place(_request(forwarded, peer=peer))

    assert seen_from("127.0.0.1", 0) is None                      # the tunnel or dev server on this machine
    assert seen_from("::1", 0) is None
    assert seen_from("::ffff:127.0.0.1", 0) is None
    assert seen_from("10.0.0.5", 0) is None                       # a proxy on the network, undeclared
    assert seen_from("49.36.12.7", 0) == "49.36.12.7"             # a phone, straight in
    assert seen_from("127.0.0.1", 2, "49.36.12.7, 127.0.0.1") == "49.36.12.7"   # tunnel + Vite, declared
    assert seen_from("10.0.0.5", 1, "192.168.1.20") == "192.168.1.20"   # an office LAN behind its proxy
    assert seen_from("2401:4900:1c2a:9f3::7", 0) == "2401:4900:1c2a:9f3::/64"   # a phone's whole line, not one address


def test_one_ipv6_connection_is_one_caller(client, mail, monkeypatch):
    """A phone's connection is a /64, and it may use any address in it for any
    request: counted whole, each was a stranger with ten wrong codes of its own."""
    from app import auth, limits

    monkeypatch.setattr(config, "TRUST_PROXY", 1)
    one, same, other = "2401:4900:1c2a:9f3::7", "2401:4900:1c2a:9f3:dead:beef:0:1", "2401:4900:1c2a:9f4::7"
    assert limits.client_ip(_request(one)) == limits.client_ip(_request(same)) != limits.client_ip(_request(other))
    assert auth._place_hash(one) == auth._place_hash(same) != auth._place_hash(other)
    # An IPv4 caller through a dual-stack socket is the same caller.
    assert limits.client_ip(_request("::ffff:1.2.3.4")) == limits.client_ip(_request("1.2.3.4")) == "1.2.3.4"
    assert auth._place_hash("::ffff:1.2.3.4") == auth._place_hash("1.2.3.4") != auth._place_hash("1.2.3.5")
    # Cloudflare is told the address, not the network it was counted by.
    assert limits.remote_address(_request(one)) == one

    who = _officer_signed_out(client, mail, monkeypatch)
    with _browser(one) as guesser:
        assert _wrong_tries(guesser, mail, who, config.OTP_WRONG_PER_DEVICE)[-1].status_code == 429
    with _browser(same) as moved:                 # no cookie, and the next address along
        r = moved.post("/api/auth/otp", json={"role": "expert", "purpose": "login", "identifier": who})
        assert r.status_code == 429 and "from here" in r.json()["detail"]


# --------------------------------------------------------------------------
# Review: visitors have their own share of the paid translation pool
# --------------------------------------------------------------------------

def test_visitors_stop_at_their_share_and_farmers_still_get_translations(monkeypatch):
    from fastapi import HTTPException

    from app import cache, voice

    monkeypatch.setattr(cache, "_counts", {})
    monkeypatch.setattr(voice.pool, "call", lambda fn: type("R", (), {"translated_text": "water"})())
    with voice.as_guest(True):
        for _ in range(voice.PAID_TRANSLATE_GUESTS_PER_MINUTE):
            assert voice._sarvam_translate("pani", "mr", "en") == "water"
        try:
            voice._sarvam_translate("pani", "mr", "en")
            raise AssertionError("a visitor past the share was translated")
        except HTTPException as exc:
            assert exc.status_code == 429
    assert voice._sarvam_translate("pani", "mr", "en") == "water"       # a farmer, same minute
    assert voice.PAID_TRANSLATE_GUESTS_PER_MINUTE < voice.PAID_TRANSLATE_PER_MINUTE


def test_a_demo_tab_reading_aloud_stops_at_the_visitors_share(client, mail, monkeypatch):
    """Read-aloud is the same paid pool. Demo tabs each had their own
    allowance and together could still empty the minute for every farmer."""
    import base64

    from app import cache, voice

    monkeypatch.setattr(cache, "_counts", {})
    monkeypatch.setattr(voice, "_providers", lambda: ["sarvam"])
    monkeypatch.setattr(voice.pool, "call",
                        lambda fn: type("R", (), {"audios": [base64.b64encode(b"RIFF").decode()]})())

    def listen(c, i):
        return c.post("/api/voice/tts", json={"text": f"{clock.today()} line {i}", "lang": "mr"}).status_code

    share = voice.PAID_TTS_GUESTS_PER_MINUTE
    with TestClient(app) as one, TestClient(app) as two:
        for visitor in (one, two):
            assert visitor.post("/api/auth/demo", json={"role": "farmer"}).status_code == 200
        heard = [listen((one, two)[i % 2], i) for i in range(share + 1)]
    assert heard[:-1] == [200] * share and heard[-1] == 502
    assert farmer_signup(client, mail).status_code == 201
    assert listen(client, share + 1) == 200
    assert voice.PAID_TTS_GUESTS_PER_MINUTE < voice.PAID_TTS_PER_MINUTE


def test_a_demo_visitors_ai_note_is_translated_out_of_the_visitors_share(client, monkeypatch):
    from app import cache, llm, voice

    monkeypatch.setattr(cache, "_mem", {})
    monkeypatch.setattr(llm, "suggest", lambda *a, **k: "Kerosene is a fuel, not a pesticide.")
    seen: list[bool] = []
    monkeypatch.setattr(voice, "translate", lambda text, s, t: seen.append(voice._GUEST.get()) or "नोंद")
    client.post("/api/auth/demo", json={"role": "farmer"})
    r = client.post("/api/labelcheck/note", json={"farm_id": 1, "product": "kerosene", "lang": "mr"})
    assert r.status_code == 200 and seen == [True], r.text


def test_krishi_counts_a_visitors_question_as_a_visitors(client, mail, monkeypatch):
    """The landing page's Krishi is the main anonymous path to the paid pool."""
    from app import krishi, voice

    seen: list[bool] = []

    def answer(*a, **k):
        seen.append(voice._GUEST.get())
        return {"lines": []}

    monkeypatch.setattr(krishi, "answer", answer)
    client.post("/api/krishi/ask", json={"text": "पाणी", "lang": "mr"})
    assert farmer_signup(client, mail).status_code == 201
    client.post("/api/krishi/ask", json={"text": "पाणी", "lang": "mr"})
    assert seen == [True, False]
    assert voice._GUEST.get() is False                  # and the flag did not outlive the request


# --------------------------------------------------------------------------
# GOff10: the shared demo officer previews an advisory and sends none
# --------------------------------------------------------------------------

def _demo_officer_draft(client, note=None) -> dict:
    client.post("/api/auth/demo", json={"role": "expert"})
    return {"target": "rice_brown_spot", "crop": "rice", "districts": ["Bhandara"], "kind": "advisory",
            "level": "high", "note": note, "audience": "all"}


def test_the_demo_officer_cannot_send_an_advisory_onto_the_demo_fields(client):
    from app.models import Alert, OfficerAdvisory

    body = _demo_officer_draft(client)
    r = client.post("/api/officials/advisories", json=body)
    assert r.status_code == 403 and r.json()["detail"] == {"code": "demo_read_only"}
    with SessionLocal() as db:
        assert db.scalar(select(Alert.id)) is None
        assert db.scalar(select(OfficerAdvisory.id)) is None


def test_the_demo_officer_still_sees_exactly_what_would_go_out(client):
    """The preview writes nothing, so it stays open: the demo shows the whole
    screen, farm count and every language, short of the send."""
    from app.models import Alert

    body = _demo_officer_draft(client, note="Scouts found it in Sakoli.")
    r = client.post("/api/officials/advisories/preview", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["farms"] >= 1 and "Scouts found it in Sakoli." in r.json()["reason"]["en"]
    with SessionLocal() as db:
        assert db.scalar(select(Alert.id)) is None


def test_what_the_demo_officer_sent_before_is_cleared_and_a_real_offices_is_not(client, mail):
    """Advisories the demo officer sent while it still could are taken down
    when the server starts; what an office sent to real farmers stays."""
    from app import office
    from app.db import _drop_demo_advisories, engine
    from app.kb import get_kb
    from app.models import Alert, OfficerAdvisory

    uid = _expert(client, mail, verified=True, supervisor=True)
    _real_farm()
    with SessionLocal() as db:
        demo_officer = User(role="expert", name="Demo expert", email="demo-x@annrakshak.local", is_demo=True)
        db.add(demo_officer)
        db.commit()
        for officer, demo in ((demo_officer, True), (db.get(User, uid), False)):
            office.issue(db, get_kb(), target="rice_brown_spot", crop="rice", districts=["Bhandara"],
                         kind="advisory", level="high", note=None, officer=officer, demo=demo)
    _drop_demo_advisories(engine)
    _drop_demo_advisories(engine)                                       # and again: nothing more to do
    with SessionLocal() as db:
        assert [a.is_demo for a in db.scalars(select(OfficerAdvisory))] == [False]
        alerts = db.scalars(select(Alert)).all()
        assert alerts and all(not db.get(Farm, a.farm_id).is_demo for a in alerts)


# --------------------------------------------------------------------------
# GOff11: the office's files show what a farmer typed, and run none of it
# --------------------------------------------------------------------------

def test_a_cell_a_spreadsheet_would_run_is_written_as_text():
    import csv
    import io

    from app import office

    buf = io.StringIO()
    w = office._Sheet(buf)
    w.writerow(['=HYPERLINK("http://x.test","Bhandara")', "+1", "-2+3", "@SUM(A1)", "\tx", "\rx",
                "Bhandara", 3, -4, 2.5, None])
    row = next(csv.reader(io.StringIO(buf.getvalue())))
    assert row[:6] == ["'" + v for v in ['=HYPERLINK("http://x.test","Bhandara")', "+1", "-2+3", "@SUM(A1)",
                                          "\tx", "\rx"]]
    assert row[6:] == ["Bhandara", "3", "-4", "2.5", ""]       # names and numbers untouched


def test_the_weekly_report_does_not_carry_a_live_formula(client):
    from app import office
    from app.kb import get_kb

    with SessionLocal() as db:
        db.add(Farm(farmer_name="X", crop="rice", sowing_date=SOWN, district='=HYPERLINK("http://x.test","B")',
                    lat=21.2, lon=79.7, area_acres=2, is_demo=False))
        db.commit()
        text = office.weekly_report(db, get_kb(), demo=False)
    assert "'=HYPERLINK" in text
    assert not any(line.startswith(("=", '"=')) for line in text.splitlines())


def test_a_district_must_be_a_place(client, mail):
    from app import geo

    assert geo.checked_district("Maharashtra", "bhandara") == ("Maharashtra", "Bhandara")
    assert geo.checked_district("Maharashtra", "Navapur Nagar") == ("Maharashtra", "Navapur Nagar")   # new, still a name
    assert geo.checked_district(None, "ಬೀದರ್‌") is not None                                       # its own script
    for bad in ('=HYPERLINK("http://x.test","B")', "+911234", "@cmd", "http://x.test", "-1"):
        assert geo.checked_district("Maharashtra", bad) is None, bad
    assert farmer_signup(client, mail, district='=HYPERLINK("http://x.test","B")').status_code == 422
    assert farmer_signup(client, mail).status_code == 201
    field = {"farmer_name": "R", "crop": "rice", "sowing_date": SOWN.isoformat(), "lat": 21.2, "lon": 79.7,
             "area_acres": 1}
    assert client.post("/api/farms", json=field | {"district": "=1+1"}).status_code == 422
    assert client.post("/api/farms", json=field | {"district": "bhandara"}).json()["district"] == "Bhandara"


def test_every_government_district_passes_as_a_place():
    from app import geo, names

    for state, v in geo.places().items():
        for d in v["districts"]:
            assert geo.checked_district(state, d["name"]) is not None, d["name"]
            if d.get("local"):
                assert names.is_village(d["local"]), d["local"]


# --------------------------------------------------------------------------
# F111: a phoned-in answer goes the farmer's own way, on a field the officer may open
# --------------------------------------------------------------------------

def _alert_on(farm_id: int, target="rice_brown_spot", outcome=None) -> int:
    from app.models import Alert

    with SessionLocal() as db:
        a = Alert(farm_id=farm_id, target=target, trigger="officer", level="high", reason={"en": "x"},
                  tasks={"en": ["look"]}, issued_on=clock.today(), outcome=outcome)
        db.add(a)
        db.commit()
        return a.id


def test_an_officer_records_only_on_a_field_they_may_open(client, mail):
    _expert(client, mail, verified=True, supervisor=False)
    stranger = _alert_on(_real_farm("Stranger", district="Latur"))
    r = client.post(f"/api/officials/alerts/{stranger}/outcome", json={"outcome": "nothing_found"})
    assert r.status_code in (403, 404)
    from app.models import Alert

    with SessionLocal() as db:
        assert db.get(Alert, stranger).outcome is None


def test_an_officer_does_not_overwrite_the_farmers_answer(client, mail):
    from app.models import Alert

    uid = _expert(client, mail, verified=True, supervisor=False)
    alert = _alert_on(_real_farm(case_for=uid), outcome="nothing_found")
    r = client.post(f"/api/officials/alerts/{alert}/outcome", json={"outcome": "found"})
    assert r.status_code == 409
    with SessionLocal() as db:
        assert db.get(Alert, alert).outcome == "nothing_found"


def test_a_phoned_in_find_opens_the_case_the_farmers_tap_would(client, mail):
    from app.kb import get_kb
    from app.models import Alert

    kb = get_kb()
    inspect_only = next(t for t, v in kb.targets.items()
                        if v["crop"] == "rice" and not (v["tier"] == "diagnosable"
                                                       and kb.crops["rice"]["photo_diagnosis"]))
    uid = _expert(client, mail, verified=True, supervisor=False)
    farm = _real_farm(case_for=uid)
    alert = _alert_on(farm, target=inspect_only)
    r = client.post(f"/api/officials/alerts/{alert}/outcome", json={"outcome": "found", "note": "rang the office"})
    assert r.status_code == 200 and r.json()["outcome"] == "found" and r.json()["case"]
    with SessionLocal() as db:
        assert db.get(Alert, alert).outcome == "found"
        assert db.scalar(select(func.count(Case.id)).join(Problem).where(Problem.farm_id == farm)) == 2


# --------------------------------------------------------------------------
# F169: an account's fields are bounded
# --------------------------------------------------------------------------

def test_an_account_holds_a_bounded_number_of_fields(client, mail, monkeypatch):
    from app import cache

    monkeypatch.setattr(cache, "_counts", {})
    monkeypatch.setattr(config, "MAX_FARMS_PER_ACCOUNT", 3)
    assert farmer_signup(client, mail).status_code == 201           # one field
    field = {"farmer_name": "R", "crop": "rice", "sowing_date": SOWN.isoformat(), "district": "Bhandara",
             "lat": 21.2, "lon": 79.7, "area_acres": 1}
    assert [client.post("/api/farms", json=field).status_code for _ in range(3)] == [201, 201, 409]
    # Said in the farmer's language: the add-field screen shows the server's sentence as it is.
    refused = client.post("/api/farms", json=field | {"lang": "mr"})
    assert refused.status_code == 409 and "शेते" in refused.json()["detail"]


def test_fields_added_in_a_day_are_bounded(client, mail, monkeypatch):
    from app import cache

    monkeypatch.setattr(cache, "_counts", {})
    assert farmer_signup(client, mail).status_code == 201
    field = {"farmer_name": "R", "crop": "rice", "sowing_date": SOWN.isoformat(), "district": "Bhandara",
             "lat": 21.2, "lon": 79.7, "area_acres": 1}
    codes = [client.post("/api/farms", json=field).status_code for _ in range(config.FARMS_ADDED_PER_DAY + 1)]
    assert codes[-1] == 429 and set(codes[:-1]) == {201}
    refused = client.post("/api/farms", json=field | {"lang": "hi"})
    assert refused.status_code == 429 and "खेत" in refused.json()["detail"] and refused.headers["Retry-After"]


def test_a_mistyped_district_costs_none_of_the_days_fields(client, mail, monkeypatch):
    from app import cache

    monkeypatch.setattr(cache, "_counts", {})
    assert farmer_signup(client, mail).status_code == 201
    field = {"farmer_name": "R", "crop": "rice", "sowing_date": SOWN.isoformat(), "district": "=1+1",
             "lat": 21.2, "lon": 79.7, "area_acres": 1, "lang": "hi"}
    for _ in range(config.FARMS_ADDED_PER_DAY + 1):
        r = client.post("/api/farms", json=field)
        assert r.status_code == 422 and "ज़िला" in r.json()["detail"]
    assert client.post("/api/farms", json=field | {"district": "Bhandara"}).status_code == 201


def test_a_test_email_is_counted_per_account_not_only_per_field(client, mail, monkeypatch):
    """Counted per field alone, twenty fields were twenty allowances of mail."""
    from app import cache

    monkeypatch.setattr(cache, "_counts", {})
    assert farmer_signup(client, mail).status_code == 201
    field = {"farmer_name": "R", "crop": "rice", "sowing_date": SOWN.isoformat(), "district": "Bhandara",
             "lat": 21.2, "lon": 79.7, "area_acres": 1}
    ids = [client.post("/api/farms", json=field).json()["id"] for _ in range(4)]
    for fid in ids:
        assert client.put(f"/api/farms/{fid}/contact", json={"email": "ramesh@example.com"}).status_code == 200
    codes = [client.post(f"/api/farms/{fid}/email/test").status_code for fid in ids for _ in range(3)]
    assert codes[:10] == [200] * 10 and set(codes[10:]) == {429}    # ten an hour for the account, not 4 x 5


# --------------------------------------------------------------------------
# F171: a pin the viewer may not open is placed only roughly
# --------------------------------------------------------------------------

def test_the_map_places_a_field_the_officer_may_not_open_only_roughly(client, mail):
    uid = _expert(client, mail, verified=True, supervisor=False)
    with SessionLocal() as db:
        other = User(role="expert", name="Colleague", email="colleague@kvk.org.in")
        db.add(other)
        db.commit()
        other_id = other.id
    mine = _real_farm("Mine", lat=21.38123, lon=79.73456, case_for=uid)
    theirs = _real_farm("Theirs", lat=21.47891, lon=79.61234, case_for=other_id)
    points = {p["farm_id"]: p for p in client.get("/api/officials/hotspots").json()["points"]}
    assert (points[mine]["lat"], points[mine]["lon"]) == (21.38123, 79.73456)     # their own: exact
    hidden = points[None]
    assert (hidden["lat"], hidden["lon"]) == (21.48, 79.61)                       # anyone else's: about a km
    assert hidden["farmer_name"] is None and theirs not in points


# --------------------------------------------------------------------------
# F173: "is this number free?" is no phone-book oracle
# --------------------------------------------------------------------------

def test_asking_whether_a_number_is_free_needs_the_person_box(client, mail, monkeypatch):
    from app import turnstile

    assert farmer_signup(client, mail).status_code == 201
    client.post("/api/auth/logout")
    # Only a proved number holds an account (auth._taken); the code here went
    # by email, so the number is proved by hand, as a texted code would.
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.pending_phone.is_not(None)))
        user.phone, user.pending_phone = user.pending_phone, None
        db.commit()
    monkeypatch.setattr(turnstile, "configured", lambda: True)
    monkeypatch.setattr(turnstile.httpx, "post",
                        lambda *a, **k: type("R", (), {"json": staticmethod(lambda: {"success": False})})())
    r = client.post("/api/auth/check", json={"phone": "9876543210"})
    assert r.status_code == 403 and "free" not in r.json()
    r = client.post("/api/auth/check", json={"phone": "9876543210", "turnstile_token": "forged"})
    assert r.status_code == 403
    monkeypatch.setattr(turnstile.httpx, "post",
                        lambda *a, **k: type("R", (), {"json": staticmethod(lambda: {"success": True})})())
    r = client.post("/api/auth/check", json={"phone": "9876543210", "turnstile_token": "a-person"})
    assert r.status_code == 200 and r.json()["field"] == "phone"


# --------------------------------------------------------------------------
# The shared demo officer reads the console and writes nothing in it
# --------------------------------------------------------------------------

DEMO_OFFICER_MAY_POST = {
    # Writes nothing: what would go out, counted and worded.
    "/api/officials/advisories/preview",
    # This browser's own notifications: no field and no case in it.
    "/api/cases/push/subscribe", "/api/cases/push/status", "/api/cases/push/unsubscribe", "/api/cases/push/test",
}


def _console_writes() -> list[tuple[str, str]]:
    """Every route of the officers' console that is not a read, off the app
    itself, so that one added tomorrow is held to this without being listed."""
    return sorted((method, path) for path, methods in app.openapi()["paths"].items()
                  if path.startswith(("/api/cases", "/api/officials"))
                  for method in methods if method != "get" and path not in DEMO_OFFICER_MAY_POST)


def _demo_case() -> int:
    """An open case on the fixture's shared demo field."""
    with SessionLocal() as db:
        farm = db.scalar(select(Farm).where(Farm.is_demo.is_(True), Farm.user_id.is_(None)))
        p = Problem(farm_id=farm.id, status="open", target="rice_blast")
        db.add(p)
        db.flush()
        c = Case(problem_id=p.id, status="open", reason="BELOW_FLOOR", created_at=clock.now())
        db.add(c)
        db.commit()
        return c.id


def test_the_demo_officer_is_refused_by_every_route_that_writes(client):
    writes = _console_writes()
    # The walk found the routes it is about: an empty walk would pass too.
    assert {("post", "/api/cases/{case_id}/resolve"), ("post", "/api/cases/{case_id}/amend"),
            ("post", "/api/cases/bulk/assign"), ("post", "/api/officials/cases/route"),
            ("post", "/api/officials/risk/run-all"), ("post", "/api/officials/watch/run")} <= set(writes)
    cid = _demo_case()
    assert client.post("/api/auth/demo", json={"role": "expert"}).status_code == 200
    assert client.get(f"/api/cases/{cid}").status_code == 200          # it reads the whole case
    for method, path in writes:
        url = path.format(case_id=cid, alert_id=1, user_id=1, question_id=1, opinion_id=1, farm_id=1, followup_id=1)
        r = client.request(method, url, json={})
        assert r.status_code == 403 and r.json()["detail"] == {"code": "demo_read_only"}, (path, r.text)


def test_what_one_demo_visitor_types_never_reaches_the_next(client):
    """One press of the demo sign-in could put any words, as an expert's
    verdict, on the field the next judge opens."""
    cid = _demo_case()
    client.post("/api/auth/demo", json={"role": "expert"})
    r = client.post(f"/api/cases/{cid}/resolve", json={
        "verdict": "corrected", "final_label": "rice_brown_spot", "expert_name": "x", "notes": "Visitor was here"})
    assert r.status_code == 403
    with TestClient(app) as judge:
        judge.post("/api/auth/demo", json={"role": "farmer"})
        home = judge.get("/api/farms/1/home")
        assert home.status_code == 200 and "Visitor was here" not in home.text
        assert [p["target"] for p in home.json()["problems"]] == ["rice_blast"]
    with SessionLocal() as db:
        assert db.get(Case, cid).status == "open"


def test_a_presenters_account_still_does_an_officers_work(client, mail):
    """A demonstration is given from ordinary accounts, which this leaves alone."""
    uid = _expert(client, mail, verified=True, supervisor=True)
    farm = _real_farm(case_for=uid)
    with SessionLocal() as db:
        cid = db.scalar(select(Case.id).join(Problem, Problem.id == Case.problem_id).where(Problem.farm_id == farm))
    assert client.post(f"/api/cases/{cid}/snooze", json={"hours": 1}).status_code == 200
    assert client.post(f"/api/cases/{cid}/wake").status_code == 200
    r = client.post(f"/api/cases/{cid}/resolve", json={
        "verdict": "confirmed", "final_label": "rice_blast", "expert_name": "x"})
    assert r.status_code == 200, r.text
