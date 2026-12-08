"""
Logica di controllo di InterSect, senza presentazione (CR1).

Questo modulo e' il solo punto in cui si decide COSA si esegue e COME; la riga di comando
(InterSect.py, run_sampler.py, gli script di studio) e la finestra grafica (gui.py) si limitano a
raccogliere i parametri e a mostrare i risultati. Non importa ne' tkinter ne' argparse, non
stampa direttamente e non chiama sys.exit: quello che ha da dire lo restituisce, lo solleva o lo
passa alla funzione `log` ricevuta.

Contenuto:
- RunConfig, STRATEGY_FIELDS, check_config, build_strategy: configurazione di una esecuzione;
- run_sampling: l'esecuzione sincrona (usata dalla riga di comando e dal processo della GUI);
- SamplingJob: la stessa esecuzione in un processo separato, che si puo' fermare;
- iter_smt_files, result_csv_path, run_study, run_directory_study: le funzioni comuni degli studi;
- available_free_vars, expected_result_csv, find_result_files, read_csv_preview: dati per la GUI.
"""
from __future__ import annotations

import argparse
import csv
import multiprocessing
import os
import queue
import signal
import subprocess
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path

from generate_ranked_linear_smt import parse_int_expr
from sampling_strategies import STRATEGIES, SamplingContext, create_strategy
from solver_utils_typed import mask_algorithm_names

DEFAULT_RESULTS_SUFFIX = "_interval_guided_sampler"
DEFAULT_THREADS = 60

# Per ogni strategia: i parametri che usa (la GUI abilita solo questi) e quelli obbligatori.
STRATEGY_FIELDS = {
    "interval-guided": ("theta", "coverage", "delta", "U", "threads", "timeout", "num_samples", "mask_algorithm"),
    "z3-baseline": ("timeout", "num_samples"),
    "hybrid": ("theta", "coverage", "delta", "timeout"),
}
REQUIRED_FIELDS = {
    "interval-guided": ("theta", "coverage", "U"),
    "z3-baseline": (),
    "hybrid": ("theta", "coverage"),
}
# Campi che, se valorizzati, la strategia ignora: check_config li segnala con un avviso.
IGNORED_CHECKED = {
    "z3-baseline": ("theta", "coverage", "U", "mask_algorithm"),
    "hybrid": ("U", "mask_algorithm"),
}


class InputError(ValueError):
    """Errore sui dati di ingresso (file inesistente, variabile sconosciuta): non e' un bug."""


@dataclass
class RunConfig:
    """Tutti i parametri di una esecuzione del campionatore."""

    file_path: Path | str | None = None
    strategy: str = "interval-guided"
    theta: int | None = None
    coverage: int | None = None
    delta: float = 0.0050
    U: int | None = None
    timeout: float | None = None
    num_samples: int | None = None
    threads: int = DEFAULT_THREADS
    free_vars: list[str] | None = None
    mask_algorithm: str | None = None


@dataclass(frozen=True)
class Issue:
    """Un problema trovato da check_config. `severity` e' "error" o "warning"."""

    severity: str
    code: str                     # missing | unsupported | ignored | invalid | file
    fields: tuple = ()
    detail: str = ""

    def message(self, name=str) -> str:
        """Testo del problema; `name` trasforma il nome del campo (la CLI aggiunge "--")."""
        names = ", ".join(name(f) for f in self.fields)
        if self.code == "missing":
            return f"the following arguments are required: {names}"
        if self.code == "unsupported":
            return f"{names} is not supported by {self.detail}"
        if self.code == "ignored":
            noun = "Option" if len(self.fields) == 1 else "Options"
            return f"{noun} ignored by {self.detail}: {names}"
        return f"{names}: {self.detail}" if names else self.detail


def errors_of(issues):
    return [i for i in issues if i.severity == "error"]


def warnings_of(issues):
    return [i for i in issues if i.severity == "warning"]


def check_config(config: RunConfig, strict: bool = False, check_file: bool = False) -> list[Issue]:
    """
    Controlla la configurazione e restituisce l'elenco dei problemi (puo' essere vuoto).

    Sempre: strategia nota, parametri obbligatori della strategia, opzioni non supportate (errori)
    e opzioni ignorate (avvisi). Con strict=True anche l'intervallo dei valori, utile alla GUI
    prima di lanciare una esecuzione lunga; la riga di comando non lo chiede, per non rifiutare
    valori che le funzioni accettavano. Con check_file=True anche l'esistenza del file.
    """
    issues: list[Issue] = []
    strategy = config.strategy
    if strategy not in STRATEGIES:
        return [Issue("error", "invalid", ("strategy",), f"unknown strategy {strategy!r}")]

    if check_file:
        if not config.file_path:
            issues.append(Issue("error", "missing", ("file_path",)))
        elif not Path(config.file_path).is_file():
            issues.append(Issue("error", "file", ("file_path",), f"SMT file not found: {config.file_path}"))

    ignored = [f for f in IGNORED_CHECKED.get(strategy, ()) if getattr(config, f) is not None]
    if ignored:
        issues.append(Issue("warning", "ignored", tuple(ignored), strategy))
    if strategy == "z3-baseline":
        return issues + _strict_issues(config) if strict else issues

    missing = [f for f in REQUIRED_FIELDS[strategy] if getattr(config, f) is None]
    if missing:
        issues.append(Issue("error", "missing", tuple(missing)))
    if strategy == "hybrid" and config.num_samples is not None:
        issues.append(Issue("error", "unsupported", ("num_samples",), "the hybrid strategy"))
    if strategy == "interval-guided" and config.mask_algorithm is not None \
            and config.mask_algorithm not in mask_algorithm_names():
        issues.append(Issue("error", "invalid", ("mask_algorithm",),
                            f"unknown algorithm {config.mask_algorithm!r}; choose one of {mask_algorithm_names()}"))
    if strict:
        issues += _strict_issues(config)
    return issues


def _strict_issues(config: RunConfig) -> list[Issue]:
    used = STRATEGY_FIELDS[config.strategy]
    checks = (
        ("theta", lambda v: v > 0, "must be positive"),
        ("coverage", lambda v: 0 < v <= 100, "must be in (0, 100]"),
        ("delta", lambda v: 0 < v < 1, "must be in (0, 1)"),
        ("U", lambda v: v > 0, "must be positive"),
        ("threads", lambda v: v >= 1, "must be at least 1"),
        ("timeout", lambda v: v > 0, "must be positive"),
        ("num_samples", lambda v: v > 0, "must be positive"),
    )
    issues = []
    for name, ok, text in checks:
        value = getattr(config, name)
        if name in used and value is not None and not ok(value):
            issues.append(Issue("error", "invalid", (name,), text))
    return issues


def build_strategy(config: RunConfig):
    """Crea la strategia di campionamento descritta dalla configurazione."""
    if config.strategy == "interval-guided":
        return create_strategy(
            "interval-guided",
            theta=config.theta,
            coverage=config.coverage,
            delta=config.delta,
            U=config.U,
            threads=config.threads,
            mask_algorithm=config.mask_algorithm,
        )
    if config.strategy == "hybrid":
        return create_strategy("hybrid", theta=config.theta, coverage=config.coverage, delta=config.delta)
    return create_strategy(config.strategy)


# ------------------------------------------------------------------------------ modulo dati
# I campi di una finestra sono testi: config_from_form li converte in una RunConfig. Sta qui, e non
# nella GUI, perche' e' logica (che cosa e' valido) e si prova senza schermo.
FORM_DEFAULTS = {
    "strategy": "interval-guided",
    "theta": "256",
    "coverage": "50",
    "delta": "0.0050",
    "U": "2**256-1",
    "threads": str(DEFAULT_THREADS),
    "timeout": "1800",
    "num_samples": "",
    "mask_algorithm": "coverage",
}
_INT_FIELDS = ("theta", "coverage", "U", "threads", "num_samples")
_FLOAT_FIELDS = ("delta", "timeout")


def config_from_form(form: dict, file_path=None, free_vars=None) -> RunConfig:
    """
    Converte i testi dei campi in una RunConfig.

    I campi che la strategia scelta non usa (STRATEGY_FIELDS) diventano None; un campo vuoto e'
    None (per timeout vuol dire nessun limite); i numeri interi accettano espressioni come
    2**256-1. L'algoritmo di maschera "coverage" e' quello predefinito e diventa None, cosi' la
    strada percorsa e' quella di prima della CR1. Solleva InputError con l'elenco dei campi non
    validi.
    """
    strategy = form.get("strategy", FORM_DEFAULTS["strategy"])
    used = STRATEGY_FIELDS.get(strategy, ())
    values, bad = {}, []
    for name in _INT_FIELDS + _FLOAT_FIELDS:
        text = str(form.get(name, FORM_DEFAULTS.get(name, ""))).strip()
        if name not in used or not text:
            values[name] = None
            continue
        try:
            values[name] = parse_int_expr(text) if name in _INT_FIELDS else float(text)
        except (argparse.ArgumentTypeError, ValueError, OverflowError, ZeroDivisionError, RecursionError):
            bad.append(name)
    if bad:
        raise InputError("invalid value for: " + ", ".join(bad))
    mask = str(form.get("mask_algorithm", "") or "").strip()
    mask_algorithm = None if mask in ("", "coverage") or "mask_algorithm" not in used else mask
    return RunConfig(
        file_path=file_path,
        strategy=strategy,
        theta=values["theta"],
        coverage=values["coverage"],
        delta=values["delta"] if values["delta"] is not None else RunConfig.delta,
        U=values["U"],
        timeout=values["timeout"],
        num_samples=values["num_samples"],
        threads=values["threads"] if values["threads"] is not None else DEFAULT_THREADS,
        free_vars=list(free_vars) if free_vars else None,
        mask_algorithm=mask_algorithm,
    )


def available_free_vars(file_path) -> list[tuple[str, str]]:
    """Variabili libere (nome, tipo) del file SMT-LIB."""
    from smt_utils import extract_free_vars_with_type_from_smt2_file

    return extract_free_vars_with_type_from_smt2_file(file_path)


def run_sampling(config: RunConfig, log=print) -> int:
    """
    Esegue il campionamento descritto da `config` e restituisce 0.

    Solleva InputError se il file non c'e' o una variabile libera non esiste; le altre eccezioni
    (per esempio quelle del solver) passano invariate. Quello che il campionatore stampa va su
    stdout; le righe [INFO] di questa funzione vanno a `log`.
    """
    from solver_utils import select_free_vars

    path = Path(config.file_path)
    if not path.exists():
        raise InputError(f"SMT file not found: {path}")
    if not path.is_file():
        raise InputError(f"Path is not a file: {path}")

    log("[INFO] Running InterSect")
    log(f"[INFO] strategy  = {config.strategy}")
    log(f"[INFO] file_path = {path}")
    log(f"[INFO] theta     = {config.theta}")
    log(f"[INFO] coverage  = {config.coverage}")
    log(f"[INFO] delta     = {config.delta}")
    log(f"[INFO] U         = {config.U}")
    log(f"[INFO] timeout   = {config.timeout}")
    if config.mask_algorithm is not None:
        log(f"[INFO] mask_strategy = {config.mask_algorithm}")
    if config.num_samples is not None:
        log(f"[INFO] num_samples = {config.num_samples}")
    if config.free_vars is not None:
        log(f"[INFO] free_var  = {config.free_vars}")

    free_vars = None
    if config.free_vars is not None:
        try:
            free_vars = select_free_vars(available_free_vars(path), keep=config.free_vars, interactive=False)
        except ValueError as exc:
            raise InputError(str(exc)) from exc

    SamplingContext(build_strategy(config)).run(
        path,
        free_vars=free_vars,
        timeout=config.timeout,
        num_samples=config.num_samples,
    )
    return 0


# ----------------------------------------------------------------------------- risultati
def result_csv_path(smt_path, coverage, results_suffix=DEFAULT_RESULTS_SUFFIX, results_root=None) -> Path:
    """Percorso del CSV che intervalGuidedSampler scrive per `smt_path` con la copertura data."""
    smt_path = Path(smt_path)
    parent_dir = Path(results_root) if results_root is not None else smt_path.parent.parent
    results_dir = parent_dir / (smt_path.parent.name + "_results" + results_suffix + "_cov" + str(coverage))
    return results_dir / smt_path.with_suffix(".csv").name


def expected_result_csv(config: RunConfig) -> Path | None:
    """Dove la strategia scrivera' il CSV, quando e' noto (solo interval-guided); altrimenti None."""
    if config.strategy != "interval-guided" or not config.file_path or config.coverage is None:
        return None
    return result_csv_path(config.file_path, config.coverage)


def find_result_files(root) -> list[Path]:
    """Tutti i file CSV sotto `root`, in ordine alfabetico (lista vuota se la cartella non c'e')."""
    root = Path(root)
    return sorted(root.rglob("*.csv")) if root.is_dir() else []


def read_csv_preview(path, max_rows: int = 50):
    """
    Legge un CSV di risultati e restituisce (intestazione, prime righe, conteggio per stato).

    Il conteggio usa la colonna "status" (SAT, UNSAT, UNKNOWN) su tutte le righe, non solo
    sull'anteprima. File vuoto: intestazione e righe vuote.
    """
    header: list[str] = []
    rows: list[list[str]] = []
    counts: dict[str, int] = {}
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader, [])
        status_index = header.index("status") if "status" in header else None
        for row in reader:
            if len(rows) < max_rows:
                rows.append(row)
            if status_index is not None and status_index < len(row):
                key = row[status_index].strip().upper()
                counts[key] = counts.get(key, 0) + 1
    return header, rows, counts


# ------------------------------------------------------------------------------- studi
def iter_smt_files(benchmark_dir, recursive: bool = False) -> list[Path]:
    """File .smt2 della cartella (anche nelle sottocartelle con recursive=True), ordinati."""
    benchmark_dir = Path(benchmark_dir)
    return sorted(benchmark_dir.rglob("*.smt2") if recursive else benchmark_dir.glob("*.smt2"))


@dataclass
class StudyResult:
    found: int = 0
    planned: int = 0
    executed: int = 0
    skipped: int = 0


def run_study(smt_files, coverages, result_path, run_one, force=False, dry_run=False, log=print,
              coverage_first=False) -> StudyResult:
    """
    Ciclo comune degli studi: per ogni coppia (file, copertura) salta i risultati gia' presenti,
    altrimenti chiama `run_one(smt_path, coverage)`. Con dry_run non esegue niente e dice cosa
    farebbe. L'ordine e' file per file (default) oppure copertura per copertura.
    """
    result = StudyResult(found=len(smt_files))
    if coverage_first:
        pairs = [(smt, cov) for cov in coverages for smt in smt_files]
    else:
        pairs = [(smt, cov) for smt in smt_files for cov in coverages]
    for smt_path, coverage in pairs:
        result.planned += 1
        csv_path = result_path(smt_path, coverage)
        if csv_path.exists() and not force:
            log(f"Skipping {smt_path} at coverage {coverage}: already processed.")
            result.skipped += 1
            continue
        if dry_run:
            log(f"Would run {smt_path} at coverage {coverage} -> {csv_path}")
            continue
        run_one(smt_path, coverage)
        result.executed += 1
    return result


def run_directory_study(benchmark_dir, coverages, sampler_options, recursive=False, force=False,
                        dry_run=False, log=print, coverage_first=False, results_suffix=DEFAULT_RESULTS_SUFFIX,
                        results_root=None):
    """
    Esegue intervalGuidedSampler su ogni .smt2 della cartella per ogni copertura.

    `sampler_options` sono gli argomenti di intervalGuidedSampler uguali per tutte le esecuzioni
    (theta, delta, timeout, ...); la copertura si aggiunge a ogni chiamata. Restituisce None se la
    cartella non contiene file SMT, altrimenti lo StudyResult.
    """
    smt_files = iter_smt_files(benchmark_dir, recursive=recursive)
    if not smt_files:
        return None
    sampler = None
    if not dry_run:
        from solver_utils_typed import intervalGuidedSampler as sampler

    def run_one(smt_path, coverage):
        sampler(smt_path, coverage=coverage, **sampler_options)

    return run_study(
        smt_files,
        coverages,
        lambda smt, cov: result_csv_path(smt, cov, results_suffix, results_root),
        run_one,
        force=force,
        dry_run=dry_run,
        log=log,
        coverage_first=coverage_first,
    )


# ----------------------------------------------------------------- esecuzione in un processo
class _QueueWriter:
    """File finto che manda alla coda ogni riga scritta; un ritorno a capo ("\\r", tqdm) sovrascrive."""

    def __init__(self, out_queue):
        self._queue = out_queue
        self._buffer = ""

    def write(self, text):
        for char in text:
            if char == "\n":
                self._queue.put(("log", self._buffer))
                self._buffer = ""
            elif char == "\r":
                self._buffer = ""
            else:
                self._buffer += char
        return len(text)

    def flush(self):
        pass

    def finish(self):
        if self._buffer:
            self._queue.put(("log", self._buffer))
            self._buffer = ""


def _run_in_child(config, out_queue):
    """Corpo del processo figlio: esegue run_sampling con l'output sulla coda."""
    if os.name != "nt":
        try:
            os.setsid()          # un gruppo di processi proprio: stop() chiude anche i processi del pool
        except OSError:
            pass
    writer = _QueueWriter(out_queue)
    sys.stdout = sys.stderr = writer
    try:
        code = run_sampling(config, log=print)
    except InputError as exc:
        writer.finish()
        out_queue.put(("error", f"[ERROR] {exc}"))
        return
    except BaseException:                       # anche SystemExit del sampler: l'utente deve vederla
        writer.finish()
        out_queue.put(("error", traceback.format_exc()))
        return
    writer.finish()
    out_queue.put(("done", code))


class SamplingJob:
    """
    Una esecuzione di run_sampling in un processo separato.

    La finestra non si blocca durante l'esecuzione e l'utente puo' fermarla con stop().
    Uso: job.start(); poi, a intervalli, job.poll() restituisce i messaggi arrivati
    ("log", testo), ("done", codice), ("error", testo) e aggiorna job.status:
    idle, running, done, error, stopped.
    """

    def __init__(self, config: RunConfig, worker=None):
        self.config = config
        self.status = "idle"
        self._worker = worker or _run_in_child
        self._context = multiprocessing.get_context("spawn")
        self._queue = self._context.Queue()
        self._process = None

    def start(self):
        if self.status == "running":
            raise RuntimeError("job already running")
        # non daemon: il campionatore crea a sua volta processi (ProcessPoolExecutor)
        self._process = self._context.Process(target=self._worker, args=(self.config, self._queue))
        self._process.start()
        self.status = "running"

    def poll(self) -> list[tuple]:
        """Messaggi arrivati dall'ultima chiamata; aggiorna lo stato. Non blocca."""
        messages = []
        while True:
            try:
                messages.append(self._queue.get_nowait())
            except queue.Empty:
                break
        for kind, _ in messages:
            if self.status == "running":
                if kind == "done":
                    self.status = "done"
                elif kind == "error":
                    self.status = "error"
        if self.status == "running" and self._process is not None and not self._process.is_alive():
            # il processo e' finito: se ha lasciato altri messaggi li prendiamo, altrimenti e' un crollo
            late = []
            try:
                while True:
                    late.append(self._queue.get(timeout=0.2))
            except queue.Empty:
                pass
            messages += late
            if any(kind == "done" for kind, _ in late):
                self.status = "done"
            elif any(kind == "error" for kind, _ in late):
                self.status = "error"
            else:
                self.status = "error"
                messages.append(("error", f"The sampling process ended unexpectedly (exit code {self._process.exitcode})."))
        return messages

    @property
    def running(self) -> bool:
        return self.status == "running"

    def stop(self):
        """Ferma il processo e i suoi figli; lo stato diventa "stopped"."""
        if self._process is not None and self._process.is_alive():
            _kill_tree(self._process.pid)
            self._process.join(timeout=5)
            if self._process.is_alive():
                self._process.terminate()
                self._process.join(timeout=5)
        if self.status == "running":
            self.status = "stopped"

    def close(self):
        """Libera la coda; da chiamare a fine uso."""
        self.stop()
        self._queue.close()


def _kill_tree(pid: int):
    """Termina il processo e i suoi discendenti (il campionatore usa un pool di processi)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
        return
    try:
        group = os.getpgid(pid)
        if group == os.getpgid(0):
            raise OSError("same process group as the caller")   # setsid non ancora eseguito: mai chiudere noi stessi
        os.killpg(group, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
