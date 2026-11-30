from types import SimpleNamespace

from fahmm.web.memory import available_bytes


def test_cgroup_cap_limits_reported_host_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "fahmm.web.memory.psutil.virtual_memory", lambda: SimpleNamespace(available=9000)
    )
    (tmp_path / "memory.max").write_text("6000", encoding="ascii")
    (tmp_path / "memory.current").write_text("2500", encoding="ascii")
    assert available_bytes(tmp_path) == 3500


def test_unlimited_or_invalid_cgroup_does_not_increase_host_available(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "fahmm.web.memory.psutil.virtual_memory", lambda: SimpleNamespace(available=4000)
    )
    (tmp_path / "memory.max").write_text("max", encoding="ascii")
    (tmp_path / "memory.current").write_text("10", encoding="ascii")
    assert available_bytes(tmp_path) == 4000
    (tmp_path / "memory.max").write_text("invalid", encoding="ascii")
    assert available_bytes(tmp_path) == 4000


def test_required_unreadable_cgroup_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "fahmm.web.memory.psutil.virtual_memory", lambda: SimpleNamespace(available=4000)
    )
    assert available_bytes(tmp_path, require_cgroup=True) == 0
    (tmp_path / "memory.max").write_text("max", encoding="ascii")
    assert available_bytes(tmp_path, require_cgroup=True) == 4000
