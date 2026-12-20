"""Regression tests for ``trigger.bin.load_acl`` and bulk-load thresholds."""

import datetime
import inspect
from types import SimpleNamespace

from utils import mock_redis

mock_redis.install()


class _FakeDevice:
    def __init__(self, node_name, acls, bulk_acls=()):
        self.nodeName = node_name
        self.acls = set(acls)
        self.bulk_acls = set(bulk_acls)

    def next_ok(self, _action, now):
        return now - datetime.timedelta(minutes=5)

    def __lt__(self, other):
        return self.nodeName < other.nodeName

    def __str__(self):
        return self.nodeName


class _FakeNetDevices:
    def __init__(self, devices):
        self._devices = {dev.nodeName: dev for dev in devices}

    def __getitem__(self, name):
        return self._devices[name]

    def all(self):
        return list(self._devices.values())


def _make_opts(**overrides):
    defaults = {
        "file": None,
        "queue": False,
        "auto": False,
        "bouncy": True,
        "bulk": False,
        "exclude": [],
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_get_work_exclude_devices_without_runtime_error(monkeypatch):
    """Excluding matching devices must not mutate ``work`` during iteration."""
    from trigger.bin import load_acl

    dev_short = _FakeDevice("foo1-abc.example.com", ["acl1"])
    dev_glob = _FakeDevice("iwg1-m.example.com", ["acl1"])
    dev_keep = _FakeDevice("bar1-abc.example.com", ["acl1"])
    devices = [dev_short, dev_glob, dev_keep]
    monkeypatch.setattr(load_acl, "nd", _FakeNetDevices(devices))

    opts = _make_opts(exclude=["foo1-abc", "iwg?-[md]*"])
    work = load_acl.get_work(opts, ["load_acl", "acl1"])

    assert work == {dev_keep: {"acl1"}}


def test_get_work_exclude_acls_drops_emptied_devices(monkeypatch):
    """Excluding ACLs must drop emptied devices without mutating during iteration."""
    from trigger.bin import load_acl

    dev_drop = _FakeDevice("foo1-abc.example.com", ["acl1"])
    dev_partial = _FakeDevice("bar1-abc.example.com", ["acl1", "acl2"])
    monkeypatch.setattr(load_acl, "nd", _FakeNetDevices([dev_drop, dev_partial]))

    opts = _make_opts(exclude=["acl1"])
    work = load_acl.get_work(opts, ["load_acl", "acl1", "acl2"])

    assert work == {dev_partial: {"acl2"}}


def test_get_work_bulk_loads_uses_default_max_hits(monkeypatch):
    """Non-bouncy ``get_work`` uses default integer ``max_hits`` for bulk loads."""
    from trigger.bin import load_acl
    from trigger.conf import settings

    sig = inspect.signature(load_acl.process_bulk_loads)
    default_max_hits = sig.parameters["max_hits"].default
    devices = [
        _FakeDevice(f"foo{idx}-abc.example.com", ["acl1"])
        for idx in range(1, default_max_hits + 2)
    ]
    monkeypatch.setattr(settings, "BULK_MAX_HITS", {})
    monkeypatch.setattr(load_acl, "nd", _FakeNetDevices(devices))

    opts = _make_opts(bouncy=False, bulk=True)
    work = load_acl.get_work(opts, ["load_acl", "acl1"])

    expected = {dev: {"acl1"} for dev in devices[:default_max_hits]}
    expected[devices[-1]] = set()
    assert work == expected


def test_process_bulk_loads_does_not_leak_acl_max_hits_override(monkeypatch):
    """Per-ACL ``BULK_MAX_HITS`` overrides must not persist to subsequent ACLs."""
    from trigger.acl.tools import process_bulk_loads
    from trigger.conf import settings

    dev_strict_1 = _FakeDevice("aaa1-abc.example.com", ["acl_strict"])
    dev_strict_2 = _FakeDevice("aaa2-abc.example.com", ["acl_strict"])
    dev_norm_1 = _FakeDevice("bbb1-xyz.example.com", ["acl_normal"])
    dev_norm_2 = _FakeDevice("bbb2-xyz.example.com", ["acl_normal"])
    dev_norm_3 = _FakeDevice("bbb3-xyz.example.com", ["acl_normal"])
    monkeypatch.setattr(settings, "BULK_MAX_HITS", {"acl_strict": 1})

    work = {
        dev_strict_1: {"acl_strict"},
        dev_strict_2: {"acl_strict"},
        dev_norm_1: {"acl_normal"},
        dev_norm_2: {"acl_normal"},
        dev_norm_3: {"acl_normal"},
    }
    result = process_bulk_loads(work, max_hits=2, force_bulk=True)

    assert result == {
        dev_strict_1: {"acl_strict"},
        dev_strict_2: set(),
        dev_norm_1: {"acl_normal"},
        dev_norm_2: {"acl_normal"},
        dev_norm_3: set(),
    }
