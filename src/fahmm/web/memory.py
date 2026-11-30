"""Conservative memory admission for local or cgroup-limited workers."""

from __future__ import annotations

from pathlib import Path

import psutil


def available_bytes(
    cgroup_root: Path = Path("/sys/fs/cgroup"), *, require_cgroup: bool = False
) -> int:
    """Return the smaller of host availability and a readable cgroup limit.

    This is an admission check, not an ongoing watchdog or an OOM guarantee.
    The container must expose its own cgroup as the mounted cgroup root.
    """
    available = int(psutil.virtual_memory().available)
    observed_cgroup = False
    for maximum, current in (
        (cgroup_root / "memory.max", cgroup_root / "memory.current"),
        (
            cgroup_root / "memory" / "memory.limit_in_bytes",
            cgroup_root / "memory" / "memory.usage_in_bytes",
        ),
    ):
        try:
            limit_text = maximum.read_text(encoding="ascii").strip()
            if limit_text == "max":
                observed_cgroup = True
                continue
            limit, used = int(limit_text), int(current.read_text(encoding="ascii").strip())
            if limit > 0 and used >= 0:
                observed_cgroup = True
                available = min(available, max(0, limit - used))
        except (OSError, ValueError):
            continue
    if require_cgroup and not observed_cgroup:
        return 0
    return max(0, available)
