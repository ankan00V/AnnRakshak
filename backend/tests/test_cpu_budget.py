# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""torch is held to the CPUs the container was given, not the host's."""

from __future__ import annotations

import os

from app.engine import vision

HOST = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)


def _v2(tmp_path, text: str):
    (tmp_path / "cpu.max").write_text(text)
    return tmp_path


def test_a_two_cpu_quota_is_two_threads_however_big_the_host(tmp_path):
    root = _v2(tmp_path, "200000 100000\n")
    assert vision.cpu_budget(root, environ={}) == min(HOST, 2)


def test_a_fractional_quota_still_gets_one_thread(tmp_path):
    assert vision.cpu_budget(_v2(tmp_path, "50000 100000\n"), environ={}) == 1


def test_no_quota_is_every_core_the_process_may_use(tmp_path):
    assert vision.cpu_budget(_v2(tmp_path, "max 100000\n"), environ={}) == HOST
    assert vision.cpu_budget(tmp_path / "absent", environ={}) == HOST


def test_a_cgroup_v1_quota_is_read_too(tmp_path):
    (tmp_path / "cpu").mkdir()
    (tmp_path / "cpu" / "cpu.cfs_quota_us").write_text("100000\n")
    (tmp_path / "cpu" / "cpu.cfs_period_us").write_text("100000\n")
    assert vision.cpu_budget(tmp_path, environ={}) == 1
    (tmp_path / "cpu" / "cpu.cfs_quota_us").write_text("-1\n")
    assert vision.cpu_budget(tmp_path, environ={}) == HOST


def test_the_operator_has_the_last_word(tmp_path):
    root = _v2(tmp_path, "200000 100000\n")
    assert vision.cpu_budget(root, environ={"ANNRAKSHAK_TORCH_THREADS": "3"}) == 3
    assert vision.cpu_budget(root, environ={"OMP_NUM_THREADS": "1"}) == 1
    assert vision.cpu_budget(root, environ={"OMP_NUM_THREADS": "nonsense"}) == min(HOST, 2)


def test_loading_the_model_caps_torch(monkeypatch):
    calls = {}

    class FakeTorch:
        @staticmethod
        def set_num_threads(n):
            calls["intra"] = n

        @staticmethod
        def set_num_interop_threads(n):
            calls["inter"] = n
            raise RuntimeError("already set")  # a reload: must not stop the model loading

    monkeypatch.setattr(vision, "cpu_budget", lambda: 2)
    assert vision._cap_threads(FakeTorch) == 2
    assert calls == {"intra": 2, "inter": 1}
