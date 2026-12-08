#!/usr/bin/env python3
"""Run intervalGuidedSampler on the generated bound-size benchmark files."""

from __future__ import annotations

"""
Script di orchestrazione ed esecuzione batch per lo studio dei limiti (bound-size study).
Scansiona ricorsivamente una cartella di benchmark SMT-LIB (.smt2) e itera su differenti 
livelli di copertura target configurabili. 
Verifica l'esistenza di risultati precedenti per evitare ridondanze (salvo forzatura) 
ed esegue il campionatore guidato da intervalli (intervalGuidedSampler) su ciascun file 
sfruttando elaborazioni multithreading, timeout e parametri personalizzabili.
"""

import argparse
from pathlib import Path

from app_core import run_directory_study
from generate_ranked_linear_smt import parse_int_expr


DEFAULT_COVERAGES = tuple(range(10, 100, 10))


def run_bounds_study(args: argparse.Namespace) -> int:
    coverages = args.coverages
    result = run_directory_study(
        args.benchmark_dir,
        coverages,
        dict(
            theta=args.theta,
            delta=args.delta,
            use_recursive_string_helpers=False,
            timeout=args.timeout,
            threads=args.threads,
        ),
        recursive=True,
        force=args.force,
    )
    if result is None:
        print(f"No SMT files found under {args.benchmark_dir}")
        return 0

    print(f"Found formulas: {result.found}")
    print(f"Coverage values: {list(coverages)}")
    print(f"Executed runs: {result.executed}")
    print(f"Skipped runs: {result.skipped}")
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the fixed-rank bound-size study.")
    parser.add_argument("--theta", type=parse_int_expr, default=256)
    parser.add_argument("--coverages", type=parse_int_expr, nargs="+", default=DEFAULT_COVERAGES)
    parser.add_argument("--delta", type=float, default=0.0050)
    parser.add_argument("--threads", type=int, default=20)
    parser.add_argument("--timeout", type=float, default=1200)
    parser.add_argument(
        "--benchmark-dir",
        type=Path,
        default=Path("benchmarks/ranked_linear_bounds"),
        help="folder containing generated SMT files for the bounds study",
    )
    parser.add_argument("--force", action="store_true", help="run even when the output CSV already exists")
    return parser


def main() -> int:
    return run_bounds_study(build_arg_parser().parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
