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

from generate_ranked_linear_smt import parse_int_expr
from sampling_strategies import STRATEGIES, SamplingContext, create_strategy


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


def validate_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Checks the options required by the chosen strategy and warns about ignored ones."""
    if args.strategy == "z3-baseline":
        ignored = [name for name in ("theta", "coverage", "U") if getattr(args, name) is not None]
        if ignored:
            print(f"[WARNING] Options ignored by z3-baseline: {', '.join('--' + n for n in ignored)}")
        return
    required = ["theta", "coverage", "U"] if args.strategy == "interval-guided" else ["theta", "coverage"]
    missing = [f"--{name}" for name in required if getattr(args, name) is None]
    if missing:
        parser.error(f"the following arguments are required: {', '.join(missing)}")
    if args.strategy == "hybrid":
        if args.U is not None:
            print("[WARNING] Option ignored by hybrid: --U")
        if args.num_samples is not None:
            parser.error("--num-samples is not supported by the hybrid strategy")


def build_strategy(args: argparse.Namespace):
    if args.strategy == "interval-guided":
        return create_strategy(
            "interval-guided",
            theta=args.theta,
            coverage=args.coverage,
            delta=args.delta,
            U=args.U,
            threads=60,
        )
    if args.strategy == "hybrid":
        return create_strategy("hybrid", theta=args.theta, coverage=args.coverage, delta=args.delta)
    return create_strategy("z3-baseline")


def main() -> int:
    parser = build_arg_parser()
    args = parser.parse_args()
    validate_args(parser, args)

    from smt_utils import extract_free_vars_with_type_from_smt2_file
    from solver_utils import select_free_vars

    if not args.file_path.exists():
        raise SystemExit(f"[ERROR] SMT file not found: {args.file_path}")
    if not args.file_path.is_file():
        raise SystemExit(f"[ERROR] Path is not a file: {args.file_path}")

    print("[INFO] Running InterSect")
    print(f"[INFO] strategy  = {args.strategy}")
    print(f"[INFO] file_path = {args.file_path}")
    print(f"[INFO] theta     = {args.theta}")
    print(f"[INFO] coverage  = {args.coverage}")
    print(f"[INFO] delta     = {args.delta}")
    print(f"[INFO] U         = {args.U}")
    print(f"[INFO] timeout   = {args.timeout}")
    if args.num_samples is not None:
        print(f"[INFO] num_samples = {args.num_samples}")
    if args.free_vars is not None:
        print(f"[INFO] free_var  = {args.free_vars}")

    free_vars = None
    if args.free_vars is not None:
        available_free_vars = extract_free_vars_with_type_from_smt2_file(args.file_path)
        free_vars = select_free_vars(
            available_free_vars,
            keep=args.free_vars,
            interactive=False,
        )

    SamplingContext(build_strategy(args)).run(
        args.file_path,
        free_vars=free_vars,
        timeout=args.timeout,
        num_samples=args.num_samples,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
