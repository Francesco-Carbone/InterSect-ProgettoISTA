"""Funzioni eseguite dal processo figlio nei test di SamplingJob (devono stare in un modulo importabile)."""
import time


def worker_ok(config, out_queue):
    out_queue.put(("log", "ciao"))
    out_queue.put(("done", 0))


def worker_error(config, out_queue):
    out_queue.put(("error", "[ERROR] boom"))


def worker_crash(config, out_queue):
    raise SystemExit(3)


def worker_slow(config, out_queue):
    out_queue.put(("log", "parte"))
    time.sleep(60)
