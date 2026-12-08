"""
Strategy Pattern per gli algoritmi di campionamento (CR2).

Interfaccia comune (SamplingStrategy), una classe concreta per ogni algoritmo attuale,
un contesto (SamplingContext) che permette di cambiare strategia a runtime e una funzione
di creazione per nome (create_strategy).

Le classi concrete NON contengono l'algoritmo: delegano alle funzioni di solver_utils_typed
(intervalGuidedSampler, z3_baseline_sampler, hybrid_state_space_sampler_typed), che restano
pubbliche e invariate. I parametri propri di ogni algoritmo si passano al costruttore; quelli
comuni a tutti (file, variabili libere, timeout, nome del CSV, numero di campioni) a sample().

Per aggiungere un algoritmo: scrivere una sottoclasse di SamplingStrategy e inserirla in
STRATEGIES.
"""
from abc import ABC, abstractmethod

import solver_utils_typed as _st


class SamplingStrategy(ABC):
    """Interfaccia comune delle strategie di campionamento."""

    name = None

    @abstractmethod
    def sample(self, smt_filepath, free_vars=None, timeout=None, output_filename=None, num_samples=None):
        """Campiona la formula SMT-LIB e restituisce l'insieme dei modelli trovati."""


class IntervalGuidedStrategy(SamplingStrategy):
    """Algoritmo di InterSect: campionamento guidato da intervalli."""

    name = "interval-guided"

    def __init__(self, theta=256, coverage=50, delta=0.0050, U=2**256 - 1, threads=None,
                 results_suffix="_interval_guided_sampler", results_root=None,
                 use_recursive_string_helpers=False, string_order=None, mask_algorithm=None):
        self.theta = theta
        self.coverage = coverage
        self.delta = delta
        self.U = U
        self.threads = threads
        self.results_suffix = results_suffix
        self.results_root = results_root
        self.use_recursive_string_helpers = use_recursive_string_helpers
        self.string_order = string_order
        self.mask_algorithm = mask_algorithm

    def sample(self, smt_filepath, free_vars=None, timeout=None, output_filename=None, num_samples=None):
        kwargs = {}
        if self.string_order is not None:
            kwargs["string_order"] = self.string_order
        if self.mask_algorithm is not None:
            kwargs["mask_algorithm"] = self.mask_algorithm
        return _st.intervalGuidedSampler(
            smt_filepath,
            free_vars=free_vars,
            theta=self.theta,
            coverage=self.coverage,
            delta=self.delta,
            use_recursive_string_helpers=self.use_recursive_string_helpers,
            U=self.U,
            timeout=timeout,
            output_filename=output_filename,
            results_suffix=self.results_suffix,
            threads=self.threads,
            num_samples=num_samples,
            results_root=self.results_root,
            **kwargs,
        )


class Z3BaselineStrategy(SamplingStrategy):
    """Baseline: Z3 invocato ripetutamente con una clausola che esclude i modelli gia' trovati."""

    name = "z3-baseline"

    def __init__(self, string_max_length=54):
        self.string_max_length = string_max_length

    def sample(self, smt_filepath, free_vars=None, timeout=None, output_filename=None, num_samples=None):
        return _st.z3_baseline_sampler(
            smt_filepath,
            free_vars=free_vars,
            max_samples=num_samples,
            string_max_length=self.string_max_length,
            output_filename=output_filename,
            timeout=timeout,
        )


class HybridStateSpaceStrategy(SamplingStrategy):
    """Campionatore ibrido tipizzato (versione precedente a InterSect)."""

    name = "hybrid"

    def __init__(self, theta=256, coverage=50, delta=0.0050, use_recursive_string_helpers=True,
                 string_max_length=54):
        self.theta = theta
        self.coverage = coverage
        self.delta = delta
        self.use_recursive_string_helpers = use_recursive_string_helpers
        self.string_max_length = string_max_length

    def sample(self, smt_filepath, free_vars=None, timeout=None, output_filename=None, num_samples=None):
        if num_samples is not None:
            raise ValueError("HybridStateSpaceStrategy non supporta num_samples.")
        return _st.hybrid_state_space_sampler_typed(
            smt_filepath,
            free_vars=free_vars,
            theta=self.theta,
            coverage=self.coverage,
            delta=self.delta,
            use_recursive_string_helpers=self.use_recursive_string_helpers,
            string_max_length=self.string_max_length,
            timeout=timeout,
            output_filename=output_filename,
        )


STRATEGIES = {
    IntervalGuidedStrategy.name: IntervalGuidedStrategy,
    Z3BaselineStrategy.name: Z3BaselineStrategy,
    HybridStateSpaceStrategy.name: HybridStateSpaceStrategy,
}


def create_strategy(name, **options):
    """Crea la strategia con il nome dato; ValueError se il nome non esiste."""
    try:
        strategy_class = STRATEGIES[name]
    except KeyError:
        raise ValueError(f"Strategia sconosciuta: {name!r}. Disponibili: {', '.join(sorted(STRATEGIES))}.") from None
    return strategy_class(**options)


class SamplingContext:
    """Contesto: tiene la strategia corrente e la puo' cambiare a runtime."""

    def __init__(self, strategy):
        self.set_strategy(strategy)

    def set_strategy(self, strategy):
        if not isinstance(strategy, SamplingStrategy):
            raise TypeError("strategy deve essere un'istanza di SamplingStrategy.")
        self._strategy = strategy

    @property
    def strategy(self):
        return self._strategy

    def run(self, smt_filepath, free_vars=None, timeout=None, output_filename=None, num_samples=None):
        return self._strategy.sample(
            smt_filepath,
            free_vars=free_vars,
            timeout=timeout,
            output_filename=output_filename,
            num_samples=num_samples,
        )
