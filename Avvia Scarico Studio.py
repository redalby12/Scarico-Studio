"""Doppio clic per avviare. Usa lo stesso Python che apre questo file: il PATH non serve."""
import importlib
import importlib.util
import os
import runpy
import subprocess
import sys
import traceback

QUI = os.path.dirname(os.path.abspath(__file__))


def pip(nome):
    comando = [sys.executable, "-m", "pip", "install", nome]
    if importlib.util.find_spec("pip") is None:
        subprocess.call([sys.executable, "-m", "ensurepip"])
    return subprocess.call(comando) == 0


try:
    os.chdir(QUI)
    sys.path.insert(0, QUI)
    print("Python", sys.version.split()[0])
    import tkinter  # noqa: F401
    for nome, serve in (("numpy", True), ("reportlab", True), ("ezdxf", False)):
        if importlib.util.find_spec(nome) is None:
            print(f"Installo {nome} (serve internet)...")
            if not pip(nome) and serve:
                raise RuntimeError(f"Non riesco a installare {nome}.")
    importlib.invalidate_caches()
    runpy.run_path(os.path.join(QUI, "scarico_studio.py"), run_name="__main__")
except Exception:
    traceback.print_exc()
    with open(os.path.join(QUI, "errore.txt"), "w", encoding="utf-8") as fh:
        fh.write(sys.version + "\n" + traceback.format_exc())
    input("\nQualcosa non va: manda il file errore.txt. Premi Invio per chiudere.")
