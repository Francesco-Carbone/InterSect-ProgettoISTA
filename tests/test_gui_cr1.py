"""Test della modifica CR1, blocco A, finestra (TC-93..TC-97).

Provano la finestra di gui.py: costruzione, abilitazione dei campi per strategia, raccolta della
configurazione, avvio e arresto con un processo finto, scheda dei risultati.
Usano tkinter vero se c'e' uno schermo; altrimenti un tkinter finto (tests/fake_tkinter.py) che
prova la logica ma non il disegno: la prova dell'aspetto della finestra e' manuale (TPS).
"""
import importlib
import sys
import time

import pytest

import scripts.app_core as core
import fake_tkinter
import scripts.solver_utils_typed as st


def _real_tk_available():
    try:
        import tkinter

        root = tkinter.Tk()
        root.destroy()
        return True
    except Exception:
        return False


REAL_TK = _real_tk_available()


@pytest.fixture
def gui(monkeypatch):
    """Modulo gui con tkinter vero (se possibile) o finto, e una finestra pronta."""
    if not REAL_TK:
        for name, module in fake_tkinter.build_modules().items():
            monkeypatch.setitem(sys.modules, name, module)
    sys.modules.pop("gui", None)
    module = importlib.import_module("gui")
    yield module
    sys.modules.pop("gui", None)


class ScriptedJob:
    """Processo finto: restituisce i messaggi in elenco, uno gruppo per ogni poll()."""

    instances = []

    def __init__(self, config, script=None):
        self.config = config
        self.script = list(script if script is not None else ScriptedJob.default_script)
        self.status = "idle"
        self.stopped = False
        ScriptedJob.instances.append(self)

    default_script = [[("log", "riga 1")], [("log", "riga 2"), ("done", 0)]]

    def start(self):
        self.status = "running"

    def poll(self):
        batch = self.script.pop(0) if self.script else []
        for kind, _ in batch:
            if kind == "done":
                self.status = "done"
            elif kind == "error":
                self.status = "error"
        return batch

    @property
    def running(self):
        return self.status == "running"

    def stop(self):
        self.stopped = True
        self.status = "stopped"


def _new_tk_root(tkinter, attempts=5):
    """Crea la finestra principale. Su alcune installazioni Windows Tk, a intermittenza, non trova i suoi
    file di avvio (init.tcl, tk.tcl) mentre pytest cattura l'output: si riprova, poi si salta il test."""
    last = None
    for _ in range(attempts):
        try:
            return tkinter.Tk()
        except tkinter.TclError as exc:
            last = exc
            time.sleep(0.3)
    pytest.skip(f"Tk non utilizzabile in questo momento: {str(last).splitlines()[0]}")


def _make_app(gui_module, job_factory=ScriptedJob):
    if REAL_TK:
        import tkinter

        root = _new_tk_root(tkinter)
        root.withdraw()
    else:
        root = gui_module.tk.Tk()
    ScriptedJob.instances.clear()
    return root, gui_module.InterSectApp(root, job_factory=job_factory)


def _run_pending(root, app):
    """Esegue le chiamate programmate con after (un giro del timer)."""
    if REAL_TK:
        root.update()
        app.poll_job()
    else:
        root.run_after()


def _state(widget):
    state = widget.cget("state")
    return "normal" if state is None else str(state)   # tkinter finto: stato mai impostato = normale


def test_tc93_costruzione_della_finestra(gui):
    root, app = _make_app(gui)
    try:
        assert app.vars["strategy"].get() == core.FORM_DEFAULTS["strategy"]
        for name, value in core.FORM_DEFAULTS.items():
            assert app.vars[name].get() == value                 # campi riempiti con i valori predefiniti
        assert sorted(app.strategy_box.cget("values")) == sorted(core.STRATEGIES)
        assert list(app.mask_box.cget("values")) == st.mask_algorithm_names()
        assert _state(app.stop_button) == "disabled" and _state(app.start_button) == "normal"
        assert app.status_var.get() == "Pronto"
    finally:
        root.destroy()


def test_tc94_campi_abilitati_per_strategia(gui):
    root, app = _make_app(gui)
    try:
        for strategy, used in core.STRATEGY_FIELDS.items():
            app.vars["strategy"].set(strategy)
            app.apply_strategy()
            for name, widget in app.entries.items():
                expected = ("readonly" if name == "mask_algorithm" else "normal") if name in used else "disabled"
                assert _state(widget) == expected, (strategy, name)
    finally:
        root.destroy()


def test_tc95_configurazione_dai_campi_e_errori(gui, tmp_path):
    smt = tmp_path / "f.smt2"
    smt.write_text("(declare-fun x () Int)\n(declare-fun y () Int)\n(assert (> x y))\n(check-sat)\n")
    root, app = _make_app(gui)
    try:
        app.file_var.set(str(smt))
        app.vars["theta"].set("8")
        app.vars["U"].set("2**10-1")
        app.vars["mask_algorithm"].set("grid")
        app.on_load_vars()
        assert list(app.vars_list.get(0, "end")) == ["x : Int", "y : Int"]
        app.vars_list.select(1) if not REAL_TK else app.vars_list.selection_set(1)
        config = app.collect_config()
        assert (config.theta, config.coverage, config.U, config.mask_algorithm) == (8, 50, 1023, "grid")
        assert config.file_path == str(smt) and config.free_vars == ["y"]

        for field, text in (("theta", "abc"), ("timeout", "x")):          # numero non valido: nessun processo
            previous = app.vars[field].get()
            app.vars[field].set(text)
            app.on_start()
            assert field in app.message_var.get() and not ScriptedJob.instances
            app.vars[field].set(previous)

        app.file_var.set(str(tmp_path / "nope.smt2"))                     # file inesistente
        app.on_start()
        assert "not found" in app.message_var.get() and not ScriptedJob.instances

        app.file_var.set(str(smt))
        app.vars["strategy"].set("hybrid")
        app.vars["num_samples"].set("5")                                   # campo non usato dalla strategia: ignorato
        app.apply_strategy()
        assert app.collect_config().num_samples is None
    finally:
        root.destroy()


def test_tc96_avvio_arresto_ed_errore(gui, tmp_path):
    smt = tmp_path / "f.smt2"
    smt.write_text("(declare-fun x () Int)\n(assert (> x 0))\n(check-sat)\n")
    root, app = _make_app(gui)
    try:
        app.file_var.set(str(smt))
        app.on_start()
        job = ScriptedJob.instances[-1]
        assert job.config.file_path == str(smt) and _state(app.start_button) == "disabled"
        assert _state(app.stop_button) == "normal" and app.status_var.get() == "In esecuzione..."
        _run_pending(root, app)
        _run_pending(root, app)
        assert "riga 1" in app.log_text.get("1.0", "end") if REAL_TK else "riga 1" in app.log_text.content
        assert app.status_var.get() == "Completato" and _state(app.start_button) == "normal"

        ScriptedJob.default_script = [[("log", "x")], [("error", "Traceback: boom")]]
        try:
            app.on_start()
            _run_pending(root, app)
            _run_pending(root, app)
        finally:
            ScriptedJob.default_script = [[("log", "riga 1")], [("log", "riga 2"), ("done", 0)]]
        assert app.status_var.get() == "Errore" and "errore" in app.message_var.get()

        app.on_start()                                                      # arresto richiesto dall'utente
        job = ScriptedJob.instances[-1]
        app.on_stop()
        assert job.stopped and app.status_var.get() == "Fermato" and _state(app.stop_button) == "disabled"

        app.on_start()                                                      # chiusura finestra con job attivo
        job = ScriptedJob.instances[-1]
        app.on_close()
        assert job.stopped
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def test_tc97_scheda_dei_risultati(gui, tmp_path):
    results = tmp_path / "bench_results_x_cov50"
    results.mkdir()
    (results / "a.csv").write_text("status,x\nSAT,1\nSAT,2\nUNSAT,\nUNKNOWN,\n")
    (results / "vuoto.csv").write_text("")
    root, app = _make_app(gui)
    try:
        app.results_dir_var.set(str(tmp_path))
        app.refresh_results()
        assert [p.name for p in app._result_files] == ["a.csv", "vuoto.csv"]
        assert app.summary_var.get() == "2 file CSV"
        if REAL_TK:
            app.files_list.selection_set(0)
        else:
            app.files_list.select(0)
        app.show_selected_result()
        assert "SAT: 2" in app.summary_var.get() and "UNSAT: 1" in app.summary_var.get()
        rows = app.table.rows if not REAL_TK else [app.table.item(i)["values"] for i in app.table.get_children()]
        assert len(rows) == 4
        app.results_dir_var.set(str(tmp_path / "non-esiste"))
        app.refresh_results()
        assert app._result_files == [] and app.summary_var.get() == "0 file CSV"
    finally:
        root.destroy()
