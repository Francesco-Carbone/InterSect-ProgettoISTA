from app_core import RunConfig, run_sampling

"""
Script di esecuzione puntuale e isolata per il campionatore guidato da intervalli (intervalGuidedSampler). 
Esegue l'analisi su un singolo file di benchmark SMT-LIB predefinito configurando parametri 
avanzati come theta=256, copertura al 50%, delta, limite superiore del dominio, timeout 
di 1800 secondi e l'impiego di 60 thread paralleli.
I parametri stanno in una RunConfig (la stessa della riga di comando e della GUI): per cambiarli
si modifica la configurazione qui sotto, oppure si usa InterSect.py o gui.py.
"""

def main():
    # file_path = "benchmarks/ranked_linear_independence/rank_13/rank_13_instance_000.smt2"
    config = RunConfig(
        file_path="benchmarks/slacks-80/10-12.slack.smt2",
        theta=256,
        coverage=50,
        delta=0.0050,
        U=2**256-1,
        timeout=1800,
        threads=60,
    )
    run_sampling(config)


if __name__ == "__main__":
    main()
