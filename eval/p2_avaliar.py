"""Avalia o P2 (telefone com DDD) sobre o corpus do baseline.

O ground truth do corpus tem só CPF/CNPJ/CARTAO/EMAIL/RG, mas todo documento
traz uma linha 'Telefone: ...'. O esperado sai dessas linhas no mesmo texto
de OCR que o sistema recebe, e é comparado com o que a API reportaria como
Telefone. Nascimento e dados bancários não existem no corpus: esses casos
ficam nas tabelas de positivo/negativo do test_api.py.

Uso:
    python eval/p2_avaliar.py
"""
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from baseline import arquivos_corpus, ler_texto
from detector import identificar_dados_sensiveis
from presidio_detector import analisar_texto
from regex_parser import extrair_evidencias, normalizar_digitos

ROTULO_FONE = re.compile(r"(?im)^telefone:[ \t]*(.+?)[ \t]*$")
TIPOS_NOVOS = ("Data de nascimento", "Agência bancária",
               "Conta bancária", "Chave PIX")


def main() -> None:
    esperados_total = 0
    acertos = 0
    reportados_total = 0
    falhas = []
    falsos_positivos = []
    novos_fora = []

    for img in arquivos_corpus():
        texto = ler_texto(img)
        esperados = {
            digitos
            for alvo in (m.group(1) for m in ROTULO_FONE.finditer(texto))
            if (digitos := normalizar_digitos(alvo))
        }
        relatorio = identificar_dados_sensiveis(
            texto, extrair_evidencias(texto), analisar_texto(texto)
        )
        reportados = {
            normalizar_digitos(item.dado)
            for item in relatorio.itens
            if item.tipo == "Telefone"
        }

        esperados_total += len(esperados)
        reportados_total += len(reportados)
        acertos += len(esperados & reportados)

        for perdido in sorted(esperados - reportados):
            falhas.append((img.name, perdido))
        for extra in sorted(reportados - esperados):
            falsos_positivos.append((img.name, extra))
        for item in relatorio.itens:
            if item.tipo in TIPOS_NOVOS:
                novos_fora.append((img.name, item.tipo, item.dado))

    recall = 100 * acertos / esperados_total if esperados_total else 0.0
    precisao = (
        100 * (reportados_total - len(falsos_positivos)) / reportados_total
        if reportados_total else 0.0
    )

    print(f"amostras esperadas : {esperados_total}")
    print(f"reportados         : {reportados_total}")
    print(f"acertos            : {acertos}")
    print(f"recall             : {recall:.0f}%")
    print(f"precisao           : {precisao:.0f}%")

    if falhas:
        print(f"\nPERDAS ({len(falhas)}):")
        for nome, valor in falhas:
            print(f"  {nome}: {valor}")
    if falsos_positivos:
        print(f"\nFALSOS POSITIVOS DE TELEFONE ({len(falsos_positivos)}):")
        for nome, valor in falsos_positivos:
            print(f"  {nome}: {valor}")
    if novos_fora:
        print(f"\nTIPOS NOVOS FORA DO ROTULO TELEFONE ({len(novos_fora)}):")
        for nome, tipo, valor in novos_fora:
            print(f"  {nome}: [{tipo}] {valor}")
    if not (falhas or falsos_positivos or novos_fora):
        print("\nsem perdas, sem falsos positivos, nenhum tipo novo fora do esperado.")


if __name__ == "__main__":
    main()
