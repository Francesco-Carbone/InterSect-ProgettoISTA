#!/usr/bin/env python3
"""
Interfaccia grafica di InterSect (CR1): solo presentazione, la logica sta in app_core.py.

Finestra Tkinter per configurare, eseguire e gestire il campionatore InterSect.
Scheda "Esecuzione": file SMT-LIB, strategia, algoritmo di maschera, parametri (abilitati
secondo la strategia), variabili libere, Avvia/Ferma e output in tempo reale.
Scheda "Risultati": elenco dei CSV prodotti, anteprima e conteggio per esito.
Cosa e' valido e come si esegue lo decide app_core: questa finestra raccoglie i campi, chiede il
controllo e mostra i messaggi. L'esecuzione gira in un processo separato (SamplingJob), cosi'
la finestra non si blocca e si puo' fermare.
Avvio: python scripts/gui.py
"""

from __future__ import annotations

import multiprocessing
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from app_core import (
    FORM_DEFAULTS,
    STRATEGY_FIELDS,
    InputError,
    SamplingJob,
    available_free_vars,
    check_config,
    config_from_form,
    errors_of,
    expected_result_csv,
    find_result_files,
    read_csv_preview,
    warnings_of,
)
from sampling_strategies import STRATEGIES
from solver_utils_typed import mask_algorithm_names

POLL_MS = 200
FIELD_LABELS = (
    ("theta", "theta"),
    ("coverage", "coverage (%)"),
    ("delta", "delta"),
    ("U", "U (universo)"),
    ("threads", "thread"),
    ("timeout", "timeout (s)"),
    ("num_samples", "numero di campioni"),
)


class InterSectApp:
    """La finestra. `job_factory` permette ai test di sostituire il processo di campionamento."""

    def __init__(self, root: tk.Tk, job_factory=SamplingJob):
        self.root = root
        self.job_factory = job_factory
        self.job = None
        self._poll_id = None
        self._expected_csv = None
        self.vars = {name: tk.StringVar(value=value) for name, value in FORM_DEFAULTS.items()}
        self.file_var = tk.StringVar()
        self.results_dir_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Pronto")
        self.message_var = tk.StringVar()
        self.entries: dict[str, ttk.Widget] = {}

        root.title("InterSect - Interval-Guided SMT Sampler")
        notebook = ttk.Notebook(root)
        notebook.pack(fill="both", expand=True, padx=8, pady=8)
        self.run_tab = ttk.Frame(notebook)
        self.results_tab = ttk.Frame(notebook)
        notebook.add(self.run_tab, text="Esecuzione")
        notebook.add(self.results_tab, text="Risultati")
        self._build_run_tab()
        self._build_results_tab()
        self.apply_strategy()
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------ costruzione
    def _build_run_tab(self):
        tab = self.run_tab
        tab.columnconfigure(1, weight=1)
        ttk.Label(tab, text="File SMT-LIB").grid(row=0, column=0, sticky="w", padx=4, pady=4)
        self.file_entry = ttk.Entry(tab, textvariable=self.file_var)
        self.file_entry.grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(tab, text="Sfoglia...", command=self.on_browse).grid(row=0, column=2, padx=4)

        ttk.Label(tab, text="Strategia").grid(row=1, column=0, sticky="w", padx=4, pady=4)
        self.strategy_box = ttk.Combobox(tab, textvariable=self.vars["strategy"], values=sorted(STRATEGIES),
                                         state="readonly")
        self.strategy_box.grid(row=1, column=1, sticky="w", padx=4)
        self.strategy_box.bind("<<ComboboxSelected>>", lambda _event: self.apply_strategy())

        ttk.Label(tab, text="Algoritmo di maschera").grid(row=2, column=0, sticky="w", padx=4, pady=4)
        self.mask_box = ttk.Combobox(tab, textvariable=self.vars["mask_algorithm"], values=mask_algorithm_names(),
                                     state="readonly")
        self.mask_box.grid(row=2, column=1, sticky="w", padx=4)
        self.entries["mask_algorithm"] = self.mask_box

        params = ttk.LabelFrame(tab, text="Parametri")
        params.grid(row=3, column=0, columnspan=3, sticky="ew", padx=4, pady=6)
        for index, (name, label) in enumerate(FIELD_LABELS):
            ttk.Label(params, text=label).grid(row=index // 2, column=(index % 2) * 2, sticky="w", padx=6, pady=3)
            entry = ttk.Entry(params, textvariable=self.vars[name], width=24)
            entry.grid(row=index // 2, column=(index % 2) * 2 + 1, sticky="w", padx=6)
            self.entries[name] = entry

        free = ttk.LabelFrame(tab, text="Variabili libere (nessuna selezione = tutte)")
        free.grid(row=4, column=0, columnspan=3, sticky="ew", padx=4, pady=4)
        self.vars_list = tk.Listbox(free, selectmode="extended", height=4, exportselection=False)
        self.vars_list.pack(side="left", fill="both", expand=True, padx=4, pady=4)
        ttk.Button(free, text="Carica variabili", command=self.on_load_vars).pack(side="right", padx=6)

        buttons = ttk.Frame(tab)
        buttons.grid(row=5, column=0, columnspan=3, sticky="w", padx=4, pady=4)
        self.start_button = ttk.Button(buttons, text="Avvia", command=self.on_start)
        self.start_button.pack(side="left", padx=4)
        self.stop_button = ttk.Button(buttons, text="Ferma", command=self.on_stop, state="disabled")
        self.stop_button.pack(side="left", padx=4)
        ttk.Button(buttons, text="Pulisci output", command=self.clear_log).pack(side="left", padx=4)
        ttk.Label(buttons, textvariable=self.status_var).pack(side="left", padx=12)

        ttk.Label(tab, textvariable=self.message_var, foreground="#b00020").grid(
            row=6, column=0, columnspan=3, sticky="w", padx=6)
        log_frame = ttk.Frame(tab)
        log_frame.grid(row=7, column=0, columnspan=3, sticky="nsew", padx=4, pady=4)
        tab.rowconfigure(7, weight=1)
        self.log_text = tk.Text(log_frame, height=14, state="disabled", wrap="word")
        scroll = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def _build_results_tab(self):
        tab = self.results_tab
        tab.columnconfigure(1, weight=1)
        ttk.Label(tab, text="Cartella dei risultati").grid(row=0, column=0, sticky="w", padx=4, pady=4)
        ttk.Entry(tab, textvariable=self.results_dir_var).grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(tab, text="Sfoglia...", command=self.on_browse_results).grid(row=0, column=2, padx=4)
        ttk.Button(tab, text="Aggiorna", command=self.refresh_results).grid(row=0, column=3, padx=4)
        self.files_list = tk.Listbox(tab, height=8, exportselection=False)
        self.files_list.grid(row=1, column=0, columnspan=4, sticky="nsew", padx=4, pady=4)
        self.files_list.bind("<<ListboxSelect>>", lambda _event: self.show_selected_result())
        self.summary_var = tk.StringVar()
        ttk.Label(tab, textvariable=self.summary_var).grid(row=2, column=0, columnspan=4, sticky="w", padx=6)
        self.table = ttk.Treeview(tab, show="headings", height=10)
        self.table.grid(row=3, column=0, columnspan=4, sticky="nsew", padx=4, pady=4)
        tab.rowconfigure(1, weight=1)
        tab.rowconfigure(3, weight=2)
        self._result_files: list[Path] = []

    # ---------------------------------------------------------------- campi
    def apply_strategy(self):
        """Abilita solo i campi che la strategia scelta usa."""
        used = STRATEGY_FIELDS[self.vars["strategy"].get()]
        for name, widget in self.entries.items():
            enabled = name in used
            if name == "mask_algorithm":
                widget.configure(state="readonly" if enabled else "disabled")
            else:
                widget.configure(state="normal" if enabled else "disabled")

    def selected_free_vars(self) -> list[str]:
        return [self.vars_list.get(i).split(":")[0].strip() for i in self.vars_list.curselection()]

    def form_values(self) -> dict:
        return {name: var.get() for name, var in self.vars.items()}

    def collect_config(self):
        """RunConfig dai campi della finestra; solleva InputError se un numero non e' valido."""
        return config_from_form(self.form_values(), file_path=self.file_var.get().strip() or None,
                                free_vars=self.selected_free_vars())

    # ------------------------------------------------------------- comandi
    def on_browse(self):
        path = filedialog.askopenfilename(title="Scegli il file SMT-LIB",
                                          filetypes=[("SMT-LIB", "*.smt2"), ("Tutti i file", "*.*")])
        if path:
            self.file_var.set(path)
            self.on_load_vars()

    def on_load_vars(self):
        self.vars_list.delete(0, "end")
        path = self.file_var.get().strip()
        if not path or not Path(path).is_file():
            self.show_message("Scegli prima un file SMT-LIB esistente.")
            return
        try:
            for name, var_type in available_free_vars(path):
                self.vars_list.insert("end", f"{name} : {var_type}")
            self.show_message("")
        except OSError as exc:
            self.show_message(f"Impossibile leggere il file: {exc}")

    def show_message(self, text: str):
        self.message_var.set(text)

    def on_start(self):
        if self.job is not None and self.job.running:
            return
        try:
            config = self.collect_config()
        except InputError as exc:
            self.show_message(str(exc))
            return
        issues = check_config(config, strict=True, check_file=True)
        errors = errors_of(issues)
        if errors:
            self.show_message("; ".join(issue.message() for issue in errors))
            return
        self.show_message("")
        for issue in warnings_of(issues):
            self.append_log(f"[WARNING] {issue.message()}")
        self._expected_csv = expected_result_csv(config)
        self.job = self.job_factory(config)
        self.job.start()
        self.set_running(True)
        self.status_var.set("In esecuzione...")
        self._schedule_poll()

    def on_stop(self):
        if self.job is not None and self.job.running:
            self.job.stop()
            self.append_log("[INFO] Esecuzione fermata dall'utente.")
            self.finish("Fermato")

    def set_running(self, running: bool):
        self.start_button.configure(state="disabled" if running else "normal")
        self.stop_button.configure(state="normal" if running else "disabled")

    def finish(self, status: str):
        self.set_running(False)
        self.status_var.set(status)
        if self._poll_id is not None:
            self.root.after_cancel(self._poll_id)
            self._poll_id = None
        if self._expected_csv is not None and self._expected_csv.parent.is_dir():
            self.results_dir_var.set(str(self._expected_csv.parent))
            self.refresh_results()

    def _schedule_poll(self):
        self._poll_id = self.root.after(POLL_MS, self.poll_job)

    def poll_job(self):
        """Porta nella finestra i messaggi del processo; si richiama da sola finche' gira."""
        self._poll_id = None
        if self.job is None:
            return
        for kind, payload in self.job.poll():
            if kind == "log":
                self.append_log(payload)
            elif kind == "done":
                self.finish("Completato")
            elif kind == "error":
                self.append_log(str(payload))
                self.show_message("L'esecuzione e' terminata con un errore (vedi output).")
                self.finish("Errore")
        if self.job.running:
            self._schedule_poll()

    def append_log(self, text: str):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def on_close(self):
        if self.job is not None and self.job.running:
            self.job.stop()
        if self._poll_id is not None:
            self.root.after_cancel(self._poll_id)
        self.root.destroy()

    # ------------------------------------------------------------ risultati
    def on_browse_results(self):
        path = filedialog.askdirectory(title="Scegli la cartella dei risultati")
        if path:
            self.results_dir_var.set(path)
            self.refresh_results()

    def refresh_results(self):
        self._result_files = find_result_files(self.results_dir_var.get().strip() or ".")
        self.files_list.delete(0, "end")
        for path in self._result_files:
            self.files_list.insert("end", str(path))
        self.summary_var.set(f"{len(self._result_files)} file CSV")

    def show_selected_result(self):
        selection = self.files_list.curselection()
        if not selection:
            return
        header, rows, counts = read_csv_preview(self._result_files[selection[0]])
        self.table.delete(*self.table.get_children())
        self.table.configure(columns=header)
        for column in header:
            self.table.heading(column, text=column)
            self.table.column(column, width=110, stretch=True)
        for row in rows:
            self.table.insert("", "end", values=row)
        summary = ", ".join(f"{key}: {value}" for key, value in sorted(counts.items())) or "nessuna riga"
        self.summary_var.set(f"{self._result_files[selection[0]].name} - {summary} (prime {len(rows)} righe)")


def main() -> int:
    multiprocessing.freeze_support()
    root = tk.Tk()
    InterSectApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
