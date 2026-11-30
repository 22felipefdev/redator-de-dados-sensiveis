r"""Guarda: todo import local de api.py precisa entrar na imagem e no volume de dev."""
import ast
import unittest
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parent.parent


def _imports_locais(caminho: Path) -> set[str]:
    arvore = ast.parse(caminho.read_text(encoding="utf-8"))
    nomes = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            nomes.update(alias.name.split(".")[0] for alias in no.names)
        elif isinstance(no, ast.ImportFrom) and no.level == 0 and no.module:
            nomes.add(no.module.split(".")[0])
    return nomes


def _modulos_transitivos() -> set[str]:
    encontrados = set()
    fila = [RAIZ / "api.py"]
    while fila:
        atual = fila.pop()
        for nome in _imports_locais(atual):
            caminho = RAIZ / f"{nome}.py"
            if caminho.is_file() and nome not in encontrados:
                encontrados.add(nome)
                fila.append(caminho)
    return encontrados


def _linhas_copy() -> list[str]:
    linhas = (RAIZ / "Dockerfile").read_text(encoding="utf-8").splitlines()
    resultado = []
    atual = ""
    for linha in linhas:
        trecho = linha.strip()
        atual = f"{atual} {trecho}" if atual else trecho
        if not atual.startswith("COPY ") or "--from=" in atual:
            atual = ""
            continue
        if not linha.rstrip().endswith("\\"):
            resultado.append(atual)
            atual = ""
    return resultado


def _arquivos_copiados() -> set[str]:
    arquivos = set()
    for linha in _linhas_copy():
        for parte in linha.split()[1:-1]:
            if parte.endswith((".py", ".json")):
                arquivos.add(Path(parte).name)
    return arquivos


class TesteImagemDaApi(unittest.TestCase):
    def test_imports_locais_estao_no_copy(self):
        faltando = sorted(
            f"{nome}.py"
            for nome in _modulos_transitivos()
            if f"{nome}.py" not in _arquivos_copiados()
        )
        self.assertEqual(faltando, [], "modulos ausentes no COPY do Dockerfile")

    def test_compose_de_desenvolvimento_monta_os_modulos(self):
        conteudo = (RAIZ / "docker-compose.yml").read_text(encoding="utf-8")
        for nome in sorted(_modulos_transitivos()):
            with self.subTest(modulo=nome):
                self.assertIn(f"./{nome}.py:/app/{nome}.py:ro", conteudo)


class TesteComposeDeProducao(unittest.TestCase):
    def test_api_e_publicada_apenas_no_loopback(self):
        compose = yaml.safe_load(
            (RAIZ / "docker-compose.prod.yml").read_text(encoding="utf-8")
        )
        api = compose["services"]["api"]
        self.assertNotIn("network_mode", api)
        portas = api.get("ports", [])
        self.assertEqual(len(portas), 1, "API deve ter uma única publicação")
        porta = portas[0]
        self.assertTrue(
            porta.startswith("127.0.0.1:"),
            f"API nao pode escutar em todas as interfaces: {porta}",
        )
        self.assertTrue(porta.endswith(":8000"))

    def test_web_continua_publica_para_o_navegador(self):
        compose = yaml.safe_load(
            (RAIZ / "docker-compose.prod.yml").read_text(encoding="utf-8")
        )
        portas = compose["services"]["web"].get("ports", [])
        self.assertEqual(len(portas), 1)
        self.assertTrue(portas[0].endswith(":8080"))


class TesteGitignore(unittest.TestCase):
    def test_idea_e_env_estao_ignorados_na_raiz(self):
        linhas = (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()
        entradas = {
            linha.strip()
            for linha in linhas
            if linha.strip() and not linha.strip().startswith("#")
        }
        for entrada in (".idea/", ".env"):
            with self.subTest(entrada=entrada):
                self.assertIn(entrada, entradas)


if __name__ == "__main__":
    unittest.main()
