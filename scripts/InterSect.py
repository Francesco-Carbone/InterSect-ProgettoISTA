#!/usr/bin/env python3
"""Command-line entry point for the InterSect interval-guided sampler."""

from __future__ import annotations

"""
Punto di ingresso da riga di comando per il campionatore guidato da intervalli InterSect.
Configura e valida i parametri essenziali (file SMT-LIB, theta, coverage, dimensione 
dell'universo U, timeout, delta e variabili libere) ed esegue il campionamento 
tramite la strategia di campionamento scelta (predefinita: intervalGuidedSampler,
Strategy Pattern, CR2).
Quando viene eseguito senza i comandi richiesti crasha
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from app_core import (
    InputError,
    RunConfig,
    build_strategy as build_config_strategy,
    check_config,
    errors_of,
    run_sampling,
    warnings_of,
)
from generate_ranked_linear_smt import parse_int_expr
from sampling_strategies import STRATEGIES
from solver_utils_typed import mask_algorithm_names

THREADS = 60
CLI_OPTIONS = {"U": "--U", "mask_algorithm": "--mask-strategy"}


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run the InterSect interval-guided sampler on a single SMT-LIB file. "
            "The required parameters are the input file and timeout; theta, coverage and U "
            "are required by the interval-guided strategy (default)."
        )
    )
    parser.add_argument(
        "file_path",
        type=Path,
        help="Path to the SMT-LIB file to sample (required).",
    )
    parser.add_argument(
        "--theta",
        type=parse_int_expr,
        default=None,
        help="Partition threshold for variables (required).",
    )
    parser.add_argument(
        "--coverage",
        type=parse_int_expr,
        default=None,
        help="Target coverage of the finite universe (required).",
    )
    parser.add_argument(
        "--delta",
        type=float,
        default=0.0050,
        help="Optional delta parameter (default: 0.0050).",
    )
    parser.add_argument(
        "--U",
        type=parse_int_expr,
        default=None,
        help="Finite universe size, for example 2**256-1 (required).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        required=True,
        help="Timeout in seconds (required).",
    )
    parser.add_argument(
        "--num-samples",
        type=parse_int_expr,
        default=None,
        help=(
            "Optional stop condition: terminate after collecting this many SAT "
            "solutions. If omitted, the sampler uses its existing stopping logic."
        ),
    )
    parser.add_argument(
        "--strategy",
        choices=sorted(STRATEGIES),
        default="interval-guided",
        help="Sampling strategy (default: interval-guided).",
    )
    parser.add_argument(
        "--mask-strategy",
        choices=mask_algorithm_names(),
        default=None,
        help="Mask generation algorithm of the interval-guided strategy (default: coverage).",
    )
    parser.add_argument(
        "--free-var",
        dest="free_vars",
        nargs="+",
        default=None,
        help=(
            "Optional free variable name(s) to keep. "
            "If omitted, all free variables are sampled."
        ),
    )
    return parser


def config_from_args(args: argparse.Namespace) -> RunConfig:
    """Traduce le opzioni della riga di comando nella configurazione condivisa con la GUI."""
    return RunConfig(
        file_path=args.file_path,
        strategy=args.strategy,
        theta=args.theta,
        coverage=args.coverage,
        delta=args.delta,
        U=args.U,
        timeout=args.timeout,
        num_samples=args.num_samples,
        threads=THREADS,
        free_vars=args.free_vars,
        mask_algorithm=args.mask_strategy,
    )


def _option_name(field: str) -> str:
    return CLI_OPTIONS.get(field, "--" + field.replace("_", "-"))


def validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Checks the options required by the chosen strategy and warns about ignored ones."""
    issues = check_config(config_from_args(args))
    for issue in warnings_of(issues):
        print(f"[WARNING] {issue.message(_option_name)}")
    for issue in errors_of(issues):
        parser.error(issue.message(_option_name))


def build_strategy(args: argparse.Namespace):
    return build_config_strategy(config_from_args(args))


def main() -> int:
    parser = build_arg_parser()
    args = parser.parse_args()
    validate_args(parser, args)
    try:
        return run_sampling(config_from_args(args))
    except InputError as exc:
        raise SystemExit(f"[ERROR] {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
