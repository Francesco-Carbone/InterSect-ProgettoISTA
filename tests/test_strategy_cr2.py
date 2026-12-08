"""Test della modifica CR2 - Strategy Pattern (TC-61..TC-76).

Verificano il risultato della CR2:
- TC-61..TC-71: strategie di campionamento (sampling_strategies.py) e opzione --strategy;
- TC-72..TC-73: strategie per la maschera (_create_mask_for_type in solver_utils_typed.py);
- TC-74..TC-76: merge_intervals (smt_utils.py), estratta dal blocco copiato in tre funzioni.
Salvo TC-71, non richiedono il solver: le funzioni di campionamento sono sostituite da mock,
perche' le strategie devono solo delegare.
"""
import ast
import random
from pathlib import Path
from unittest import mock

import numpy as np
import pytest

import scripts.InterSect as InterSect
import scripts.sampling_strategies as ss
import scripts.smt_utils as sm
import scripts.solver_utils as su
import scripts.solver_utils_typed as st
from helpers import count_status, csv_path, read_rows, seed_all

ROOT = Path(__file__).resolve().parent.parent
SMT = "f.smt2"


class FakeStrategy(ss.SamplingStrategy):
    """Strategia di prova: registra le chiamate e restituisce un insieme riconoscibile."""

    def __init__(self, label):
        self.label = label
        self.calls = []

    def sample(self, smt_filepath, free_vars=None, timeout=None, output_filename=None, num_samples=None):
        self.calls.append((smt_filepath, free_vars, timeout, output_filename, num_samples))
        return {self.label}


# ----------------------------------------------------- strategie di campionamento
def test_tc61_interfaccia_astratta_e_sottoclassi():
    with pytest.raises(TypeError):
        ss.SamplingStrategy()
    for cls in (ss.IntervalGuidedStrategy, ss.Z3BaselineStrategy, ss.HybridStateSpaceStrategy):
        assert issubclass(cls, ss.SamplingStrategy)


def test_tc62_create_strategy_restituisce_la_classe_del_nome():
    assert isinstance(ss.create_strategy("interval-guided"), ss.IntervalGuidedStrategy)
    assert isinstance(ss.create_strategy("z3-baseline"), ss.Z3BaselineStrategy)
    assert isinstance(ss.create_strategy("hybrid"), ss.HybridStateSpaceStrategy)
    assert set(ss.STRATEGIES) == {"interval-guided", "z3-baseline", "hybrid"}
    assert ss.create_strategy("interval-guided", theta=4).theta == 4


def test_tc63_create_strategy_nome_sconosciuto():
    with pytest.raises(ValueError):
        ss.create_strategy("random-walk")


def test_tc64_interval_guided_delega_a_intervalGuidedSampler():
    strategy = ss.IntervalGuidedStrategy(theta=4, coverage=30, delta=0.01, U=1000, threads=2,
                                         results_suffix="_x", results_root="res")
    with mock.patch.object(st, "intervalGuidedSampler", return_value={"S"}) as fn:
        result = strategy.sample(SMT, free_vars=[("x", "Int")], timeout=9, output_filename="o.csv",
                                 num_samples=5)
    assert result == {"S"}
    fn.assert_called_once_with(
        SMT, free_vars=[("x", "Int")], theta=4, coverage=30, delta=0.01,
        use_recursive_string_helpers=False, U=1000, timeout=9, output_filename="o.csv",
        results_suffix="_x", threads=2, num_samples=5, results_root="res")


def test_tc65_hybrid_delega_a_hybrid_state_space_sampler_typed():
    strategy = ss.HybridStateSpaceStrategy(theta=8, coverage=40, delta=0.02, string_max_length=10)
    with mock.patch.object(st, "hybrid_state_space_sampler_typed", return_value={"H"}) as fn:
        result = strategy.sample(SMT, free_vars=None, timeout=3, output_filename="h.csv")
    assert result == {"H"}
    fn.assert_called_once_with(
        SMT, free_vars=None, theta=8, coverage=40, delta=0.02, use_recursive_string_helpers=True,
        string_max_length=10, timeout=3, output_filename="h.csv")


def test_tc66_z3_baseline_delega_con_num_samples_come_max_samples():
    strategy = ss.Z3BaselineStrategy(string_max_length=12)
    with mock.patch.object(st, "z3_baseline_sampler", return_value={"B"}) as fn:
        result = strategy.sample(SMT, free_vars=[("x", "Int")], timeout=7, output_filename="b.csv",
                                 num_samples=6)
    assert result == {"B"}
    fn.assert_called_once_with(
        SMT, free_vars=[("x", "Int")], max_samples=6, string_max_length=12, output_filename="b.csv",
        timeout=7)


def test_tc67_hybrid_rifiuta_num_samples():
    with mock.patch.object(st, "hybrid_state_space_sampler_typed") as fn:
        with pytest.raises(ValueError):
            ss.HybridStateSpaceStrategy().sample(SMT, num_samples=3)
    fn.assert_not_called()


def test_tc68_contesto_cambia_strategia_a_runtime():
    first, second = FakeStrategy("first"), FakeStrategy("second")
    context = ss.SamplingContext(first)
    assert context.strategy is first
    assert context.run(SMT, timeout=5, num_samples=2) == {"first"}
    context.set_strategy(second)
    assert context.strategy is second
    assert context.run(SMT, free_vars=[("x", "Int")], output_filename="o.csv") == {"second"}
    assert first.calls == [(SMT, None, 5, None, 2)]
    assert second.calls == [(SMT, [("x", "Int")], None, "o.csv", None)]


def test_tc69_contesto_rifiuta_oggetti_che_non_sono_strategie():
    with pytest.raises(TypeError):
        ss.SamplingContext(object())
    context = ss.SamplingContext(FakeStrategy("a"))
    with pytest.raises(TypeError):
        context.set_strategy(lambda *args, **kwargs: None)
    assert context.strategy.label == "a"


def _parse(*argv):
    parser = InterSect.build_arg_parser()
    return parser, parser.parse_args(["f.smt2", "--timeout", "10", *argv])


def test_tc70_opzione_strategy_da_riga_di_comando():
    parser, args = _parse("--theta", "256", "--coverage", "50", "--U", "1000")
    assert args.strategy == "interval-guided"          # valore predefinito: comportamento invariato
    InterSect.validate_args(parser, args)
    assert isinstance(InterSect.build_strategy(args), ss.IntervalGuidedStrategy)

    parser, args = _parse("--strategy", "z3-baseline")
    InterSect.validate_args(parser, args)               # theta, coverage e U non servono
    assert isinstance(InterSect.build_strategy(args), ss.Z3BaselineStrategy)

    parser, args = _parse("--strategy", "hybrid", "--theta", "8", "--coverage", "40")
    InterSect.validate_args(parser, args)
    assert isinstance(InterSect.build_strategy(args), ss.HybridStateSpaceStrategy)

    with pytest.raises(SystemExit):                    # nome non valido
        _parse("--strategy", "random-walk")
    parser, args = _parse("--coverage", "50", "--U", "1000")
    with pytest.raises(SystemExit):                    # manca --theta per interval-guided
        InterSect.validate_args(parser, args)
    parser, args = _parse("--strategy", "hybrid", "--theta", "8", "--coverage", "40", "--num-samples", "3")
    with pytest.raises(SystemExit):                    # hybrid non supporta --num-samples
        InterSect.validate_args(parser, args)


def _real_z3():
    try:
        import z3
        z3.Solver()
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _real_z3(), reason="serve z3-solver")
def test_tc71_contesto_e_funzione_diretta_danno_lo_stesso_risultato(fixture_file, tmp_path):
    smt = fixture_file("f1")
    direct_root, context_root = tmp_path / "direct", tmp_path / "context"
    direct = st.intervalGuidedSampler(str(smt), results_root=str(direct_root))
    via_context = ss.SamplingContext(ss.IntervalGuidedStrategy(results_root=str(context_root))).run(str(smt))
    rows_direct = read_rows(csv_path(direct_root, smt))
    rows_context = read_rows(csv_path(context_root, smt))
    assert len(direct) == len(via_context) == 3
    assert len(rows_direct) == len(rows_context) == 9
    for status in ("SAT", "UNSAT"):
        assert count_status(rows_direct, status) == count_status(rows_context, status)
    assert list(rows_direct[0]) == list(rows_context[0])


# ----------------------------------------------------- strategie per la maschera
def test_tc72_strategia_scelta_per_tipo():
    assert isinstance(st._mask_strategy_for("String"), st.StringMaskStrategy)
    for var_type in ("Int", "(_ BitVec 8)", "Bool", "Real"):
        assert isinstance(st._mask_strategy_for(var_type), st.NumericMaskStrategy)
    with pytest.raises(TypeError):
        st.MaskStrategy()


def test_tc73_create_mask_for_type_non_cambia_il_risultato():
    for var_type, lb, ub, cov, delta in (("Int", 0, 999, 50, 0.005), ("(_ BitVec 8)", 0, 255, 50, 0.01),
                                         ("String", 0, 999, 50, 0.005)):
        seed_all(5)
        expected = su.create_mask_with_coverage(lb, ub, target_coverage=cov, delta=delta)
        seed_all(5)
        assert st._create_mask_for_type(var_type, lb, ub, cov, delta) == expected


# ----------------------------------------------------------- merge_intervals
def _reference_merge(intervals):
    """Blocco originale copiato in create_mask_with_coverage, create_mask e create_string_mask_with_coverage."""
    intervals.sort(key=lambda x: x[0])
    merged = []
    for interval in intervals:
        if not merged:
            merged.append(interval)
        else:
            last_start, last_end = merged[-1]
            curr_start, curr_end = interval
            if curr_start <= last_end:
                merged[-1] = (last_start, max(last_end, curr_end))
            else:
                merged.append(interval)
    return merged


@pytest.mark.parametrize("intervals, expected", [
    ([], []),
    ([(3, 5)], [(3, 5)]),
    ([(0, 4), (2, 6)], [(0, 6)]),                       # sovrapposti
    ([(0, 10), (2, 3)], [(0, 10)]),                     # contenuto
    ([(0, 4), (4, 6)], [(0, 6)]),                       # estremi coincidenti
    ([(0, 4), (5, 6)], [(0, 4), (5, 6)]),               # adiacenti ma non sovrapposti: restano separati
    ([(8, 9), (0, 1), (4, 5)], [(0, 1), (4, 5), (8, 9)]),
])
def test_tc74_merge_intervals_casi(intervals, expected):
    assert sm.merge_intervals(list(intervals)) == expected


def test_tc75_merge_intervals_ordina_sul_posto_e_restituisce_una_nuova_lista():
    intervals = [(8, 9), (0, 1), (4, 6), (5, 7)]
    merged = sm.merge_intervals(intervals)
    assert intervals == [(0, 1), (4, 6), (5, 7), (8, 9)]   # il chiamante usa la lista ordinata
    assert merged == [(0, 1), (4, 7), (8, 9)]
    assert merged is not intervals


def test_tc76_merge_intervals_uguale_al_blocco_originale_e_senza_copie():
    rng = random.Random(7)
    for _ in range(200):
        n = rng.randint(0, 12)
        base = [(rng.randint(0, 50), 0) for _ in range(n)]
        data = [(a, a + rng.randint(0, 15)) for a, _ in base]
        assert sm.merge_intervals(list(data)) == _reference_merge(list(data))
    tree = ast.parse((ROOT / "scripts" / "solver_utils.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):                         # nessuna lista "merged" costruita a mano
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.List) and not node.value.elts:
            assert all(getattr(t, "id", None) != "merged" for t in node.targets)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "merge_intervals"]
    assert len(calls) == 3
