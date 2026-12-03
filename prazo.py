"""Prazo total da requisição e timeout de cada chamada ao Tesseract."""
import os
import threading
import time

TEMPO_TOTAL = max(1.0, float(os.getenv("TEMPO_TOTAL_OCR", "60")))
TESSERACT_TIMEOUT = max(1.0, float(os.getenv("TESSERACT_TIMEOUT", "30")))
_local = threading.local()


class LimiteDeTempoError(RuntimeError):
    """O prazo total da requisição se esgotou antes da conclusão."""


def iniciar() -> None:
    """Marca o início do prazo na thread que atende a requisição."""
    _local.inicio = time.monotonic()


def finalizar() -> None:
    """Libera o prazo ao fim da requisição, inclusive em caso de erro."""
    _local.inicio = None


def restante() -> float:
    """Segundos disponíveis; fora de uma requisição, devolve o teto cheio."""
    inicio = getattr(_local, "inicio", None)
    if inicio is None:
        return TEMPO_TOTAL
    return max(0.0, TEMPO_TOTAL - (time.monotonic() - inicio))


def verificar() -> None:
    """Falha fechada quando não sobra tempo para continuar."""
    if restante() <= 0:
        raise LimiteDeTempoError(
            f"OCR excedeu o prazo total de {TEMPO_TOTAL:g} s da requisição."
        )


def chamar_tesseract(funcao, *args, **kwargs):
    """Chama o Tesseract com timeout e dentro do prazo total restante."""
    verificar()
    limite = float(kwargs.pop("limite", TESSERACT_TIMEOUT))
    prazo = max(0.001, min(limite, restante()))
    try:
        return funcao(*args, **kwargs, timeout=prazo)
    except TypeError as erro:
        if "timeout" not in str(erro).lower():
            raise
        return funcao(*args, **kwargs)
    except Exception as erro:
        if "timed out" in str(erro).lower():
            raise LimiteDeTempoError(
                f"OCR excedeu o prazo de {prazo:g} s por chamada."
            ) from erro
        raise
