"""Decoders for large flat maps must not emit one huge else-if chain.

Verilator 5.052 runs out of memory parsing an ``else if`` chain of about 1400
branches (fixed upstream by verilator#9127), so the address decoder splits long
chains into consecutive independent chains.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from peakrdl_busdecoder.cpuif.apb.apb_cpuif import APB4CpuifFlat
from peakrdl_busdecoder.decode_logic_gen import MAX_DECODE_CHAIN

from .conftest import ExportedDesign
from .helpers import parse_decode_assigns, route


def _flat_rdl(count: int) -> str:
    regs = "\n".join(f"    reg {{regwidth=32; field {{sw=rw; hw=r;}} f;}} r{i};" for i in range(count))
    return f"addrmap top {{\n{regs}\n}};\n"


def _longest_else_if_run(module_text: str) -> int:
    longest = run = 0
    for line in module_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("if (") and stripped.endswith("begin"):
            run = 1
        elif stripped.startswith("end else if ("):
            run += 1
        longest = max(longest, run)
    return longest


class TestLargeDecodeChain:
    # Not a multiple of the chain length so the last chain is short.
    COUNT = 2 * MAX_DECODE_CHAIN + 37

    @classmethod
    def _probe_indices(cls) -> list[int]:
        # route() is slow, so probe both sides of every chain boundary instead of every register.
        edges = {0, cls.COUNT - 1}
        for boundary in range(MAX_DECODE_CHAIN, cls.COUNT, MAX_DECODE_CHAIN):
            edges.update({boundary - 1, boundary})
        return sorted(edges)

    def test_every_register_still_routes_to_itself(
        self, export_design: Callable[..., ExportedDesign]
    ) -> None:
        design = export_design(_flat_rdl(self.COUNT), top="top", max_decode_depth=0)
        assert _longest_else_if_run(design.module_text) == MAX_DECODE_CHAIN

        for flavor in ("wr", "rd"):
            assigns = parse_decode_assigns(design.module_text, flavor)
            for i in self._probe_indices():
                assert route(assigns, 4 * i) == [f"r{i}"], f"[{flavor}] r{i}"
            assert route(assigns, 4 * self.COUNT) == ["cpuif_err"]

    def test_small_map_keeps_single_chain_with_error_else(
        self, export_design: Callable[..., ExportedDesign]
    ) -> None:
        design = export_design(_flat_rdl(4), top="top", max_decode_depth=0)
        assert _longest_else_if_run(design.module_text) == 4
        for flavor in ("wr", "rd"):
            assert re.search(rf"end else begin\s+cpuif_{flavor}_sel\.cpuif_err = 1'b1;", design.module_text)


@pytest.mark.verilator
def test_verilator_lints_map_past_its_parser_chain_limit(
    export_design: Callable[..., ExportedDesign], tmp_path: Path
) -> None:
    verilator = shutil.which("verilator")
    if verilator is None:
        pytest.skip("Verilator is required")

    design = export_design(_flat_rdl(2000), top="top", cpuif_cls=APB4CpuifFlat, max_decode_depth=0)
    out_dir = tmp_path / "lint"
    out_dir.mkdir()
    (out_dir / "top.sv").write_text(design.module_text)
    (out_dir / "top_pkg.sv").write_text(design.package_text)

    lint = subprocess.run(
        [
            verilator,
            "--lint-only",
            "-Wall",
            "-Wno-DECLFILENAME",
            "-Wno-UNUSEDPARAM",
            "-Wno-UNUSEDSIGNAL",
            "-Wno-GENUNNAMED",
            "--top-module",
            "top",
            "top_pkg.sv",
            "top.sv",
        ],
        cwd=out_dir,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert lint.returncode == 0, lint.stderr
