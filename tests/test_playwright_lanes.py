"""Tests for scripts/playwright_lanes.py (#521).

The gate's default of 8 Playwright lanes was benchmarked on a 32 GB /
32-core machine (#402). On an 8 GB / 8-core Mac the same 8 lanes swapped
and each full run failed a different handful of tests. The default now
comes from the machine: 2 GB of RAM per lane, no more lanes than CPUs,
capped at the 10 ports the gate owns (8 until 2026-12-05). A machine
that reports nothing keeps 8.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from scripts import playwright_lanes as pl

GIB = 1024 ** 3


class TestLaneCount:
    @pytest.mark.parametrize(("cpus", "ram_gib", "expected"), [
        (32, 32, 10),   # the 32 GB Windows box: 10 since 2026-12-05
        (24, 20, 10),   # 20 GB is exactly 10 lanes of RAM
        (16, 18, 9),    # 18 GB: RAM-bound at 9
        (8, 8, 4),      # the 8 GB Mac that failed at 8 (#521)
        (4, 16, 4),     # few cores: CPU-bound
        (12, 12, 6),
        (8, 3, 1),      # tiny box still runs, serially
    ])
    def test_sized_by_ram_and_cpus(self, cpus, ram_gib, expected):
        assert pl.lane_count(cpus, ram_gib * GIB) == expected

    def test_never_more_than_the_ports_the_gate_owns(self):
        assert pl.lane_count(64, 256 * GIB) == pl.LANE_MAX == 10

    def test_unknown_ram_falls_back_to_cpus(self):
        assert pl.lane_count(6, None) == 6

    def test_unknown_ram_with_many_cpus_stops_at_the_cap(self):
        assert pl.lane_count(32, None) == pl.LANE_MAX

    def test_unknown_cpus_falls_back_to_ram(self):
        assert pl.lane_count(None, 12 * GIB) == 6

    def test_nothing_known_keeps_the_old_default(self):
        assert pl.lane_count(None, None) == pl.UNKNOWN_DEFAULT == 8

    def test_cap_and_unknown_default_fit_the_gates_ports(self):
        """The gate owns :5111..:5111+LANE_MAX-1 and falls back to 8."""
        gate = (Path(__file__).resolve().parent.parent
                / "scripts" / "run_all_gates.sh").read_text(encoding="utf-8")
        assert f"LANE_MAX={pl.LANE_MAX}\n" in gate
        assert "PLAYWRIGHT_WORKERS=8\n" in gate
        assert pl.UNKNOWN_DEFAULT <= pl.LANE_MAX


class TestDetection:
    def test_this_machine_reports_ram(self):
        ram = pl.total_ram_bytes()
        assert ram is None or ram > GIB  # None only where detection is unsupported

    def test_main_prints_one_lane_count(self, capsys):
        assert pl.main([]) == 0
        out = capsys.readouterr().out
        assert out.strip().isdigit()
        assert 1 <= int(out) <= pl.LANE_MAX
        assert out == out.strip()  # no newline: the gate reads it with $( )
