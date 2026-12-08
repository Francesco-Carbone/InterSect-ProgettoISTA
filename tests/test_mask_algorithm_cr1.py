"""Test della modifica CR1, blocco B: scelta dell'algoritmo di maschera (TC-77..TC-83).

Verificano il registro degli algoritmi (MASK_ALGORITHMS), l'algoritmo "grid" (create_mask_grid),
la propagazione del nome fino a _create_mask_for_type e l'opzione --mask-strategy.
Non richiedono il solver: le funzioni di campionamento sono sostituite da mock.
"""
import ast
import random
from pathlib import Path
from unittest import mock

import pytest

import scripts.InterSect as InterSect
import scripts.sampling_strategies as ss
import scripts.solver_utils as su
import scripts.solver_utils_typed as st
from helpers import seed_all

ROOT = Path(__file__).resolve().parent.parent


def _mask_coverage(mask, lb, ub):
    return sum(e - s for s, e in mask) / (ub - lb) * 100


# ---------------------------------------------------------------- registro
def test_tc77_registro_e_nome_sconosciuto():
    assert st.mask_algorithm_names() == ["coverage", "grid"]
    assert isinstance(st.create_mask_strategy("grid"), st.GridMaskStrategy)
    assert isinstance(st.create_mask_strategy("grid"), st.MaskStrategy)
    # "coverage" (e nessun nome) e' la scelta per tipo della CR2
    assert isinstance(st.create_mask_strategy("coverage", "String"), st.StringMaskStrategy)
    assert isinstance(st.create_mask_strategy(None, "Int"), st.NumericMaskStrategy)
    with pytest.raises(ValueError):
        st.create_mask_strategy("random-walk")
    with pytest.raises(ValueError):
        st._create_mask_for_type("Int", 0, 99, 50, 0.01, mask_algorithm="random-walk")


# ------------------------------------------------------------ create_mask_grid
@pytest.mark.parametrize("lb,ub,coverage,delta", [
    (0, 10**6, 50, 0.005),
    (0, 2**256 - 1, 30, 0.005),
    (-1000, 1000, 70, 0.01),
    (0, 255, 50, 0.01),
])
def test_tc78_create_mask_grid_copertura_e_forma(lb, ub, coverage, delta):
    seed_all(3)
    mask = su.create_mask_grid(lb, ub, coverage, delta)
    assert mask and mask == sorted(mask)
    assert all(lb <= s <= e <= ub for s, e in mask)                  # dentro il dominio
    assert all(mask[i][1] < mask[i + 1][0] for i in range(len(mask) - 1))   # fusi: senza sovrapposizioni
    assert abs(_mask_coverage(mask, lb, ub) - coverage) <= 1.0       # entro una fascia (delta <= 1%)


def test_tc78_create_mask_grid_riproducibile_e_errore():
    seed_all(11)
    first = su.create_mask_grid(0, 10**6, 40, 0.005)
    seed_all(11)
    assert su.create_mask_grid(0, 10**6, 40, 0.005) == first
    seed_all(12)
    assert su.create_mask_grid(0, 10**6, 40, 0.005) != first         # il seme cambia le fasce scelte
    with pytest.raises(ValueError):
        su.create_mask_grid(5, 4, 50, 0.005)
    assert su.create_mask_grid(7, 7, 50, 0.005) == [(7, 7)]           # dominio di un solo valore


# ------------------------------------------------------------------ strategia
def test_tc79_grid_mask_strategy_delega_per_ogni_tipo():
    with mock.patch.object(st, "create_mask_grid", return_value=[(1, 2)]) as grid:
        for var_type in ("Int", "(_ BitVec 8)", "String"):
            strategy = st._mask_strategy_for(var_type, "grid")
            assert isinstance(strategy, st.GridMaskStrategy)
            assert strategy.create(0, 99, 50, 0.01, string_domain=None) == [(1, 2)]
        assert grid.call_count == 3
        grid.assert_called_with(0, 99, 50, 0.01)


def test_tc80_predefinito_invariato():
    for algorithm in (None, "coverage"):
        assert isinstance(st._mask_strategy_for("String", algorithm), st.StringMaskStrategy)
        for var_type in ("Int", "(_ BitVec 8)", "Bool"):
            assert isinstance(st._mask_strategy_for(var_type, algorithm), st.NumericMaskStrategy)
        for var_type, lb, ub, cov, delta in (("Int", 0, 999, 50, 0.005), ("(_ BitVec 8)", 0, 255, 50, 0.01),
                                             ("String", 0, 999, 50, 0.005)):
            seed_all(5)
            expected = su.create_mask_with_coverage(lb, ub, target_coverage=cov, delta=delta)
            seed_all(5)
            assert st._create_mask_for_type(var_type, lb, ub, cov, delta, mask_algorithm=algorithm) == expected


def test_tc81_create_mask_for_type_sceglie_per_nome():
    for var_type in ("Int", "(_ BitVec 8)", "String"):
        seed_all(9)
        expected = su.create_mask_grid(0, 10**6, 50, 0.005)
        seed_all(9)
        assert st._create_mask_for_type(var_type, 0, 10**6, 50, 0.005, mask_algorithm="grid") == expected


# ------------------------------------------------------------- propagazione
def test_tc82_il_nome_arriva_a_create_mask_for_type():
    seen = []

    def fake(var_type, lb, ub, coverage, delta, string_domain=None, mask_algorithm=None):
        seen.append(mask_algorithm)
        return [(lb, ub)]

    with mock.patch.object(st, "_create_mask_for_type", side_effect=fake):
        base = ("x", "Int", 0, 99, 50, 0.01, None)
        assert st._build_typed_mask_entry(base) == ("x", "Int", [(0, 99)])                # tupla di 7: invariata
        assert st._build_typed_mask_entry(base + ("grid",)) == ("x", "Int", [(0, 99)])    # tupla di 8
        with mock.patch.object(st, "add_mask_typed"):
            pairs = st._generate_and_apply_typed_masks_parallel(
                [("x", "Int", 0, 99), ("y", "Int", 0, 9)], "tmp.smt2", 50, 0.01, False, None,
                max_workers=1, mask_algorithm="grid",
            )
    assert [name for name, _ in pairs] == ["x", "y"]
    assert seen == [None, "grid", "grid", "grid"]

    tree = ast.parse((ROOT / "scripts" / "solver_utils_typed.py").read_text(encoding="utf-8"))
    sampler = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "intervalGuidedSampler")
    assert "mask_algorithm" in [a.arg for a in sampler.args.args]
    calls = [n for n in ast.walk(sampler) if isinstance(n, ast.Call)
             and getattr(n.func, "id", None) == "_generate_and_apply_typed_masks_parallel"]
    assert len(calls) == 1
    assert "mask_algorithm" in [k.arg for k in calls[0].keywords]


# ----------------------------------------------------- strategia e riga di comando
def test_tc83_strategia_e_opzione_mask_strategy():
    with mock.patch.object(st, "intervalGuidedSampler", return_value={"ok"}) as sampler:
        strategy = ss.create_strategy("interval-guided", mask_algorithm="grid")
        assert strategy.mask_algorithm == "grid"
        strategy.sample("f.smt2", timeout=5)
        assert sampler.call_args.kwargs["mask_algorithm"] == "grid"
        sampler.reset_mock()
        ss.create_strategy("interval-guided").sample("f.smt2", timeout=5)
        assert "mask_algorithm" not in sampler.call_args.kwargs      # senza opzione: chiamata come prima della CR1

    parser = InterSect.build_arg_parser()
    base = ["f.smt2", "--timeout", "5", "--theta", "4", "--coverage", "30", "--U", "100"]
    args = parser.parse_args(base + ["--mask-strategy", "grid"])
    InterSect.validate_args(parser, args)
    assert InterSect.build_strategy(args).mask_algorithm == "grid"
    assert parser.parse_args(base).mask_strategy is None
    assert InterSect.build_strategy(parser.parse_args(base)).mask_algorithm is None
    with pytest.raises(SystemExit):                                 # nome non valido
        parser.parse_args(base + ["--mask-strategy", "random-walk"])
    ignored = parser.parse_args(["f.smt2", "--timeout", "5", "--strategy", "z3-baseline", "--mask-strategy", "grid"])
    InterSect.validate_args(parser, ignored)                         # solo un avviso
