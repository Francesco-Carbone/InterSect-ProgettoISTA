"""Test della modifica CR1, blocco A: logica separata dalla presentazione (TC-84..TC-92).

Provano app_core.py (controlli, strategia, modulo dati, esecuzione, risultati, studi, processo)
e che gli script a riga di comando siano rimasti sottili. Il campionatore e' sostituito da mock:
il comportamento numerico e' coperto da TC-70 e dai test di regressione.
"""
import ast
import csv
import importlib
import io
import contextlib
import time
from pathlib import Path
from unittest import mock

import pytest

import scripts.app_core as core
import scripts.sampling_strategies as ss
import scripts.solver_utils_typed as st

ROOT = Path(__file__).resolve().parent.parent


def cfg(**kw):
    base = dict(file_path="f.smt2", strategy="interval-guided", theta=4, coverage=30, U=100)
    base.update(kw)
    return core.RunConfig(**base)


def codes(issues):
    return sorted((i.severity, i.code, i.fields) for i in issues)


# ------------------------------------------------------------------ check_config
def test_tc84_check_config_per_strategia():
    assert core.check_config(cfg()) == []
    assert codes(core.check_config(cfg(theta=None, U=None))) == [("error", "missing", ("theta", "U"))]
    assert codes(core.check_config(cfg(mask_algorithm="random-walk"))) == [("error", "invalid", ("mask_algorithm",))]
    assert core.check_config(cfg(mask_algorithm="grid")) == []
    # z3-baseline: niente obbligatori, parametri di InterSect ignorati (avviso)
    base = core.RunConfig(file_path="f", strategy="z3-baseline")
    assert core.check_config(base) == []
    assert codes(core.check_config(core.RunConfig(file_path="f", strategy="z3-baseline", theta=3, mask_algorithm="grid"))) \
        == [("warning", "ignored", ("theta", "mask_algorithm"))]
    # hybrid: num_samples non supportato, U ignorata
    hybrid = core.RunConfig(file_path="f", strategy="hybrid", theta=4, coverage=30)
    assert core.check_config(hybrid) == []
    assert ("error", "unsupported", ("num_samples",)) in codes(core.check_config(
        core.RunConfig(file_path="f", strategy="hybrid", theta=4, coverage=30, num_samples=5)))
    assert ("warning", "ignored", ("U",)) in codes(core.check_config(
        core.RunConfig(file_path="f", strategy="hybrid", theta=4, coverage=30, U=9)))
    assert core.check_config(core.RunConfig(strategy="boh"))[0].code == "invalid"
    # messaggi: la CLI aggiunge "--"
    issue = core.check_config(cfg(theta=None, U=None))[0]
    assert issue.message(lambda n: "--" + n) == "the following arguments are required: --theta, --U"


def test_tc84_check_config_strict_e_file(tmp_path):
    assert core.check_config(cfg(coverage=0)) == []                       # senza strict: come la CLI di prima
    assert codes(core.check_config(cfg(coverage=0), strict=True)) == [("error", "invalid", ("coverage",))]
    assert codes(core.check_config(cfg(coverage=101, delta=1.5, threads=0), strict=True)) == [
        ("error", "invalid", ("coverage",)), ("error", "invalid", ("delta",)), ("error", "invalid", ("threads",))]
    assert core.check_config(cfg(), strict=True) == []
    # un parametro non usato dalla strategia non viene controllato nell'intervallo
    z3 = core.RunConfig(file_path="f", strategy="z3-baseline", timeout=-1)
    assert codes(core.check_config(z3, strict=True)) == [("error", "invalid", ("timeout",))]
    assert core.check_config(core.RunConfig(strategy="z3-baseline", file_path=None), check_file=True)[0].code == "missing"
    assert core.check_config(cfg(file_path=tmp_path / "no.smt2"), check_file=True)[0].code == "file"
    present = tmp_path / "a.smt2"
    present.write_text("(check-sat)")
    assert core.check_config(cfg(file_path=present), check_file=True) == []
    assert core.errors_of(core.check_config(cfg(theta=None))) and not core.warnings_of(core.check_config(cfg()))


# ------------------------------------------------------------- build_strategy
def test_tc85_build_strategy_e_campi_coerenti():
    assert set(core.STRATEGY_FIELDS) == set(ss.STRATEGIES) == set(core.REQUIRED_FIELDS)
    s = core.build_strategy(cfg(delta=0.01, threads=2, mask_algorithm="grid"))
    assert isinstance(s, ss.IntervalGuidedStrategy)
    assert (s.theta, s.coverage, s.delta, s.U, s.threads, s.mask_algorithm) == (4, 30, 0.01, 100, 2, "grid")
    assert core.build_strategy(cfg()).mask_algorithm is None
    h = core.build_strategy(core.RunConfig(strategy="hybrid", theta=4, coverage=30, delta=0.02))
    assert isinstance(h, ss.HybridStateSpaceStrategy) and (h.theta, h.coverage, h.delta) == (4, 30, 0.02)
    assert isinstance(core.build_strategy(core.RunConfig(strategy="z3-baseline")), ss.Z3BaselineStrategy)
    # i campi richiesti sono usati dalla strategia
    for name, required in core.REQUIRED_FIELDS.items():
        assert set(required) <= set(core.STRATEGY_FIELDS[name])
    # i nomi dei campi sono attributi di RunConfig
    for fields in core.STRATEGY_FIELDS.values():
        assert all(hasattr(core.RunConfig(), f) for f in fields)


# ------------------------------------------------------------ config_from_form
def test_tc86_config_from_form():
    form = dict(core.FORM_DEFAULTS, num_samples="7")
    c = core.config_from_form(form, "f.smt2", ["x"])
    assert (c.theta, c.coverage, c.delta, c.U, c.threads, c.timeout, c.num_samples) == (
        256, 50, 0.005, 2**256 - 1, core.DEFAULT_THREADS, 1800.0, 7)
    assert c.mask_algorithm is None and c.free_vars == ["x"] and c.file_path == "f.smt2"   # "coverage" = predefinito
    assert core.config_from_form(dict(form, mask_algorithm="grid")).mask_algorithm == "grid"
    assert core.config_from_form(dict(form, timeout="")).timeout is None
    assert core.config_from_form(dict(form), free_vars=[]).free_vars is None
    # campi non usati dalla strategia -> None
    z = core.config_from_form(dict(form, strategy="z3-baseline", mask_algorithm="grid"))
    assert (z.theta, z.coverage, z.U, z.mask_algorithm, z.num_samples) == (None, None, None, None, 7)
    h = core.config_from_form(dict(form, strategy="hybrid"))
    assert (h.U, h.threads, h.num_samples, h.mask_algorithm) == (None, core.DEFAULT_THREADS, None, None)
    # valori non validi: elenco dei campi
    for bad in ({"theta": "abc"}, {"U": "2**"}, {"delta": "x"}, {"timeout": "1,5"}, {"coverage": "1/0"}):
        with pytest.raises(core.InputError) as err:
            core.config_from_form(dict(form, **bad))
        assert next(iter(bad)) in str(err.value)
    with pytest.raises(core.InputError, match="theta, coverage"):
        core.config_from_form(dict(form, theta="a", coverage="b"))


# --------------------------------------------------------------- run_sampling
def test_tc87_run_sampling(fixture_file, tmp_path):
    path = fixture_file("f1")
    lines = []
    with mock.patch.object(core, "SamplingContext") as context:
        assert core.run_sampling(cfg(file_path=path, mask_algorithm="grid", free_vars=["y"], timeout=9), log=lines.append) == 0
    args, kwargs = context.return_value.run.call_args
    assert Path(args[0]) == Path(path) and kwargs["timeout"] == 9 and kwargs["num_samples"] is None
    assert [n for n, _ in kwargs["free_vars"]] == ["y"]
    assert lines[0] == "[INFO] Running InterSect" and "[INFO] mask_strategy = grid" in lines
    assert "[INFO] free_var  = ['y']" in lines
    lines.clear()
    with mock.patch.object(core, "SamplingContext") as context:
        core.run_sampling(cfg(file_path=path), log=lines.append)
    assert not any("mask_strategy" in line for line in lines)           # predefinito: nessuna riga in piu'
    assert context.return_value.run.call_args.kwargs["free_vars"] is None
    with pytest.raises(core.InputError, match="not found"):
        core.run_sampling(cfg(file_path=tmp_path / "no.smt2"), log=lambda m: None)
    with pytest.raises(core.InputError, match="not a file"):
        core.run_sampling(cfg(file_path=tmp_path), log=lambda m: None)
    with pytest.raises(core.InputError):
        core.run_sampling(cfg(file_path=path, free_vars=["nope"]), log=lambda m: None)
    with mock.patch.object(core, "SamplingContext") as context:        # le altre eccezioni passano invariate
        context.return_value.run.side_effect = RuntimeError("solver")
        with pytest.raises(RuntimeError, match="solver"):
            core.run_sampling(cfg(file_path=path), log=lambda m: None)


# ------------------------------------------------------------------ risultati
def test_tc88_percorsi_e_lettura_dei_risultati(tmp_path):
    smt = tmp_path / "bench" / "solution_space" / "a.smt2"
    smt.parent.mkdir(parents=True)
    smt.write_text("(check-sat)")
    expected = tmp_path / "bench" / "solution_space_results_interval_guided_sampler_cov25" / "a.csv"
    assert core.result_csv_path(smt, 25) == expected
    assert core.result_csv_path(smt, 25, "_x", tmp_path / "r") == tmp_path / "r" / "solution_space_results_x_cov25" / "a.csv"
    assert core.expected_result_csv(cfg(file_path=smt, coverage=25)) == expected
    assert core.expected_result_csv(cfg(file_path=smt, strategy="hybrid")) is None
    assert core.expected_result_csv(cfg(file_path=None)) is None

    folder = tmp_path / "res"
    (folder / "sub").mkdir(parents=True)
    with open(folder / "sub" / "b.csv", "w", newline="") as f:
        csv.writer(f).writerows([["x", "status"], [1, "SAT"], [2, "sat"], [3, "UNSAT"], [4, "UNKNOWN"]])
    (folder / "a.csv").write_text("")
    (folder / "nota.txt").write_text("x")
    assert [p.name for p in core.find_result_files(folder)] == ["a.csv", "b.csv"]
    assert core.find_result_files(tmp_path / "nulla") == []
    header, rows, counts = core.read_csv_preview(folder / "sub" / "b.csv", max_rows=2)
    assert header == ["x", "status"] and len(rows) == 2 and counts == {"SAT": 2, "UNSAT": 1, "UNKNOWN": 1}
    assert core.read_csv_preview(folder / "a.csv") == ([], [], {})


def test_tc88_variabili_libere(fixture_file):
    assert core.available_free_vars(fixture_file("f1")) == [("x", "Int"), ("y", "Int")]


# --------------------------------------------------------------------- studi
def test_tc89_run_study(tmp_path):
    files = [tmp_path / "a.smt2", tmp_path / "b.smt2"]
    done = []

    def result_path(smt, cov):
        return tmp_path / f"{smt.stem}_{cov}.csv"

    def run_one(smt, cov):
        done.append((smt.stem, cov))
        result_path(smt, cov).write_text("status\n")

    log = []
    r = core.run_study(files, [10, 20], result_path, run_one, log=log.append)
    assert done == [("a", 10), ("a", 20), ("b", 10), ("b", 20)]
    assert (r.found, r.planned, r.executed, r.skipped) == (2, 4, 4, 0)
    done.clear()
    r = core.run_study(files, [10, 30], result_path, run_one, log=log.append, coverage_first=True)
    assert done == [("a", 30), ("b", 30)] and (r.executed, r.skipped) == (2, 2)
    assert any("Skipping" in line and "coverage 10" in line for line in log)
    done.clear()
    r = core.run_study(files, [10], result_path, run_one, force=True, log=log.append)
    assert len(done) == 2 and r.skipped == 0
    done.clear()
    log.clear()
    r = core.run_study(files, [40], result_path, run_one, dry_run=True, log=log.append)
    assert done == [] and (r.planned, r.executed) == (2, 0) and all(l.startswith("Would run") for l in log)


def test_tc89_run_directory_study(tmp_path):
    bench = tmp_path / "bench" / "set"
    (bench / "sub").mkdir(parents=True)
    for p in (bench / "a.smt2", bench / "sub" / "c.smt2"):
        p.write_text("(check-sat)")
    assert core.run_directory_study(tmp_path / "vuota", [10], {}) is None
    calls = []

    def fake(path, **kw):
        calls.append((Path(path).name, kw))
        p = core.result_csv_path(path, kw["coverage"])
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("status\n")

    with mock.patch.object(st, "intervalGuidedSampler", side_effect=fake):
        r = core.run_directory_study(bench, [10, 20], {"theta": 8, "timeout": 5}, log=lambda m: None)
        assert [c[0] for c in calls] == ["a.smt2"] * 2 and calls[0][1] == {"theta": 8, "timeout": 5, "coverage": 10}
        assert (r.found, r.executed) == (1, 2)
        r = core.run_directory_study(bench, [10, 20], {"theta": 8}, recursive=True, log=lambda m: None)
        assert (r.found, r.executed, r.skipped) == (2, 2, 2)
    with mock.patch.object(st, "intervalGuidedSampler") as sampler:    # dry-run non importa ne' chiama il campionatore
        r = core.run_directory_study(bench, [50], {}, dry_run=True, log=lambda m: None)
        assert sampler.call_count == 0 and r.planned == 1


STUDIES = (
    ("run_solution_space_study", "run_solution_space_study", "solution_space", "_interval_guided_sampler"),
    ("run_bounds_study", "run_bounds_study", "ranked_linear_bounds", None),
    ("run_dependences_study", "run_dependences_study", "ranked_linear_independence", None),
)


@pytest.mark.parametrize("module,func,folder,_", STUDIES)
def test_tc90_script_di_studio_sottili_e_equivalenti(module, func, folder, _, tmp_path, monkeypatch):
    mod = importlib.import_module(module)
    tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert "app_core" in imported                                       # il ciclo comune sta in app_core
    assert not any(isinstance(n, ast.FunctionDef) and n.name in ("run_study", "_result_csv_path") for n in ast.walk(tree))

    monkeypatch.chdir(tmp_path)
    bench = tmp_path / "benchmarks" / folder / ("" if module == "run_solution_space_study" else "sub")
    bench.mkdir(parents=True)
    for n in ("a", "b"):
        (bench / f"{n}.smt2").write_text("(check-sat)")
    calls = []

    def fake(path, **kw):
        calls.append((Path(path).name, kw["coverage"]))
        p = core.result_csv_path(path, kw["coverage"], kw.get("results_suffix", "_interval_guided_sampler"),
                                 kw.get("results_root"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("status\n")

    with mock.patch.object(st, "intervalGuidedSampler", side_effect=fake):
        run = getattr(mod, func)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            first = run(mod.build_arg_parser().parse_args(["--coverages", "10", "20"]))
            n_first = len(calls)
            second = run(mod.build_arg_parser().parse_args(["--coverages", "10", "20", "30"]))
        assert first == second == 0
        assert n_first == 4 and len(calls) == 4 + 2                     # al secondo giro solo la copertura 30
        assert "Skipping" in out.getvalue()
        if module == "run_solution_space_study":                        # solo questo script ha --dry-run
            with contextlib.redirect_stdout(out):
                run(mod.build_arg_parser().parse_args(["--coverages", "40", "--dry-run"]))
            assert len(calls) == 6                                      # dry-run: nessuna chiamata


def test_tc90_run_sampler_e_intersect_sottili():
    for name in ("InterSect", "run_sampler"):
        mod = importlib.import_module(name)
        tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
        imports = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert "app_core" in imports
    core_tree = ast.parse((ROOT / "scripts" / "app_core.py").read_text(encoding="utf-8"))
    core_imports = {a.name.split(".")[0] for n in ast.walk(core_tree) if isinstance(n, ast.Import) for a in n.names}
    core_imports |= {n.module.split(".")[0] for n in ast.walk(core_tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert "tkinter" not in core_imports
    # nessun input/exit/print diretto nella logica (la presentazione e' di CLI e GUI)
    calls = {getattr(n.func, "id", None) for n in ast.walk(core_tree) if isinstance(n, ast.Call)}
    assert "input" not in calls and "exit" not in calls
    gui_tree = ast.parse((ROOT / "scripts" / "gui.py").read_text(encoding="utf-8"))
    gui_imports = {n.module.split(".")[0] for n in ast.walk(gui_tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not ({"solver_utils", "z3", "smt_utils"} & gui_imports)          # la finestra non tocca il solver
    assert "run_sampling" not in {n.id for n in ast.walk(gui_tree) if isinstance(n, ast.Name)}   # lo lancia SamplingJob


# ------------------------------------------------------------------- processo
def _wait(job, timeout=30):
    messages, end = [], time.time() + timeout
    while time.time() < end and job.running:
        messages += job.poll()
        time.sleep(0.05)
    messages += job.poll()
    return messages


def test_tc91_sampling_job_ok_errore_e_crollo():
    import job_workers

    job = core.SamplingJob(cfg(), worker=job_workers.worker_ok)
    assert job.status == "idle" and not job.running
    job.start()
    try:
        assert job.status == "running"
        with pytest.raises(RuntimeError):
            job.start()
        assert _wait(job) == [("log", "ciao"), ("done", 0)] and job.status == "done"
    finally:
        job.close()

    job = core.SamplingJob(cfg(), worker=job_workers.worker_error)
    job.start()
    try:
        assert _wait(job) == [("error", "[ERROR] boom")] and job.status == "error"
    finally:
        job.close()

    job = core.SamplingJob(cfg(), worker=job_workers.worker_crash)       # il processo muore senza messaggi
    job.start()
    try:
        messages = _wait(job)
        assert job.status == "error" and "unexpectedly" in messages[-1][1] and "3" in messages[-1][1]
    finally:
        job.close()


def test_tc91_sampling_job_stop():
    import job_workers

    job = core.SamplingJob(cfg(), worker=job_workers.worker_slow)
    job.start()
    try:
        messages, end = [], time.time() + 30                         # l'avvio del processo (spawn) e' lento su Windows
        while ("log", "parte") not in messages and time.time() < end:
            messages += job.poll()
            time.sleep(0.1)
        assert job.running and ("log", "parte") in messages
        started = time.time()
        job.stop()
        assert job.status == "stopped" and not job._process.is_alive() and time.time() - started < 20
        assert job.poll() == []
    finally:
        job.close()


def test_tc91_queue_writer_e_figlio():
    import queue

    q = queue.Queue()
    w = core._QueueWriter(q)
    w.write("riga uno\nbarra 10%\rbarra 50%\rbarra 100%\nresto")
    w.finish()
    got = []
    while not q.empty():
        got.append(q.get())
    assert got == [("log", "riga uno"), ("log", "barra 100%"), ("log", "resto")]    # \r sovrascrive
    # corpo del figlio, eseguito qui con la coda: successo, InputError, eccezione qualunque
    import sys
    out, err = sys.stdout, sys.stderr
    try:
        for side_effect, kind in ((None, "done"), (core.InputError("x"), "error"), (SystemExit(2), "error")):
            q = queue.Queue()
            with mock.patch.object(core, "run_sampling", side_effect=side_effect, return_value=0):
                core._run_in_child(cfg(), q)
            sys.stdout, sys.stderr = out, err
            msgs = []
            while not q.empty():
                msgs.append(q.get())
            assert msgs[-1][0] == kind
    finally:
        sys.stdout, sys.stderr = out, err


# ---------------------------------------------- riga di comando e arresto sicuro
def test_tc92_riga_di_comando_usa_i_controlli_comuni(capsys):
    import scripts.InterSect as InterSect

    parser = InterSect.build_arg_parser()
    args = parser.parse_args(["f.smt2", "--timeout", "5"])           # mancano --theta --coverage --U
    with pytest.raises(SystemExit):
        InterSect.validate_args(parser, args)
    assert "the following arguments are required: --theta, --coverage, --U" in capsys.readouterr().err
    args = parser.parse_args(["f.smt2", "--timeout", "5", "--strategy", "hybrid", "--theta", "4", "--coverage", "30", "--num-samples", "5"])
    with pytest.raises(SystemExit):
        InterSect.validate_args(parser, args)
    assert "--num-samples is not supported by the hybrid strategy" in capsys.readouterr().err


@pytest.mark.skipif(core.os.name == "nt", reason="solo POSIX")
def test_tc92_arresto_non_chiude_il_processo_chiamante():
    with mock.patch.object(core.os, "getpgid", return_value=1234), \
         mock.patch.object(core.os, "killpg") as killpg, mock.patch.object(core.os, "kill") as kill:
        core._kill_tree(99999)                                       # stesso gruppo del chiamante: niente killpg
    killpg.assert_not_called()
    kill.assert_called_once_with(99999, core.signal.SIGTERM)
    with mock.patch.object(core.os, "getpgid", side_effect=lambda pid: 77 if pid else 1234), \
         mock.patch.object(core.os, "killpg") as killpg:
        core._kill_tree(99999)                                       # gruppo proprio: si chiude tutto il gruppo
    killpg.assert_called_once_with(77, core.signal.SIGTERM)
