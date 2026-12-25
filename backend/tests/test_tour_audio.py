# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The recorded tour and sign-up help say what the screen says.

ListenButton plays the pre-recorded clip first (ui/kit.tsx), so a clip made
from older wording is heard instead of the text on screen — in Tamil, once,
the word for a cattle farm the text had long since dropped. The manifests keep
the digest of the words each clip was made from; this recomputes them from the
app's own text, offline, and names every clip that has fallen behind. The fix
is to run make_tour_audio.py, which remakes exactly those."""

import make_tour_audio as M


def test_every_clip_says_what_the_screen_says():
    assert M.stale() == [], "re-run backend/make_tour_audio.py for these"


def test_there_is_a_clip_for_every_tour_step_and_help_line():
    for lang in M.LANGS:
        assert set(M.texts(lang)) == set(M.STEPS), lang
        assert set(M.help_texts(lang)) == set(M.HELP), lang
