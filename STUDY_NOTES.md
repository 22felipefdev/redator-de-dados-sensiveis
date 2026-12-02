# Estudo: PrivacyDocs — `redator-de-dados-sensiveis`

> Repo: https://github.com/22felipefdev/redator-de-dados-sensiveis
> Objetivo do estudo: entender **por que a API não devolve o documento** e como a redação passou a ser aplicada no servidor, com o navegador apenas exibindo a prévia.
> Método: README → entrypoint → fluxo → testes → `git log`. Regra: nenhuma afirmação sem arquivo/linha ou commit.

---

## 1. Resumo em 30 segundos

É um monorepo com uma **API FastAPI que detecta e aplica a redação** e um **front React/TypeScript que só exibe a prévia**. O texto do documento **não sai do servidor** em modo padrão: a API responde com os itens sensíveis e, para imagens, as coordenadas das palavras. O navegador usa essas coordenadas apenas para destacar os itens na prévia; ao confirmar, o front envia a escolha para `/api/censurar`, que devolve o arquivo já redigido. O pipeline de detecção é determinístico: **regex ∩ Presidio**, com Tesseract para OCR e spaCy PT — sem LLM, sem chave de API, sem internet em produção.

**Exceção — IA contextual (opt-in):** com `IA_CONTEXTO=1`, o texto do documento é enviado ao provedor externo configurado (ex.: OpenRouter). Antes de sair, a API cobre com `█` todos os trechos já decididos por regex/Presidio (incluindo repetições e formas escritas de CNPJ), preservando índices e quebras de linha; sugestões sobreposta a uma área confirmada são descartadas. Só o que sobrar depois da máscara pode sair para o provedor. A escolha final continua sendo do cliente (`selecionar_por_padrao: false`, `revisar: true`). Nunca saem fornecedor, modelo nem chave — apenas `ia_contexto_disponivel`.

A tese central: **a separação API/front não é arquitetural por conveniência, é uma decisão de privacidade.**

---

## 2. Contexto do sistema

```mermaid
flowchart LR
    U[Usuario] --> W["web/ - React + TypeScript"]
    W -->|"POST /api/analisar - multipart"| A["api.py - FastAPI"]
    A --> O["ocr.py / ocr_posicoes.py<br/>Tesseract idioma por"]
    A --> X["regex_parser.py"]
    A --> P["presidio_detector.py<br/>spaCy pt_core_news_sm"]
    X --> D["detector.py<br/>intersecao regex e Presidio"]
    P --> D
    O --> D
    D --> A
    A -->|"AnaliseResponse<br/>sem texto bruto"| W
    W -->|"POST /api/censurar<br/>redacao no servidor"| S["arquivo anonimizado"]
```

---

## 3. Fluxo principal — "dia na vida" de um upload de imagem

```mermaid
sequenceDiagram
    participant U as Navegador
    participant A as api.py
    participant O as ocr_posicoes
    participant X as regex_parser
    participant P as presidio_detector
    participant D as detector

    U->>A: POST /api/analisar (arquivo)
    A->>A: valida extensao, assinatura e limite de 20 MB
    A->>O: analisar_imagem(caminho)
    O-->>A: texto + posicoes das palavras
    A->>X: extrair_evidencias(texto)
    X-->>A: 7 grupos de candidatos
    A->>P: analisar_texto(texto)
    P-->>A: entidades validadas
    A->>D: identificar_dados_sensiveis
    D-->>A: Relatorio com itens
    A-->>U: AnaliseResponse sem campo texto
    U->>A: POST /api/censurar (arquivo + itens escolhidos)
    A-->>U: arquivo redigido
```

**Arquivos reais do fluxo:** `web/src/App.ts:239` (`analisar`) → `api.py:143` (`analisar`) → `ocr_posicoes.py:22` (`analisar_imagem`) → `regex_parser.py:229` (`extrair_evidencias`) → `presidio_detector.py:122` (`analisar_texto`) → `detector.py:104` (`identificar_dados_sensiveis`).

---

## 4. Pipeline de decisão do detector

```mermaid
flowchart TD
    T[texto do OCR] --> E["extrair_evidencias - regex"]
    T --> PR["analisar_texto - Presidio"]
    E --> C["cruzar_evidencias<br/>intersecao por tipo"]
    PR --> C
    C --> R1["CPF prevalece sobre RG<br/>mesmos digitos nao contam duas vezes"]
    C --> R2["CNPJ prevalece sobre cartao"]
    C --> R3["emails reparados: so regex<br/>entrar com revisar = true"]
    R1 --> REL["Relatorio / ItemSensivel"]
    R2 --> REL
    R3 --> REL
```

O ponto mais interessante do código: **nada é inferido**. `detector.py:109-113` deixa explícito — só entra o que regex e Presidio confirmaram. Quando o OCR não leu o `@`, o e-mail reparado entra marcado para revisão humana (`detector.py:94-99`, `regex_parser.py:188-197`).

---

## 5. Modelo de dados

```mermaid
classDiagram
    class Relatorio {
        +list itens
    }
    class ItemSensivel {
        +str dado
        +str tipo
        +str risco
        +bool revisar
        +str original
    }
    class AnaliseResponse {
        +str arquivo
        +PosicoesResponse posicoes
        +list itens
    }
    class PosicoesResponse {
        +int largura
        +int altura
        +list palavras
    }
    Relatorio "1" *-- "many" ItemSensivel
    AnaliseResponse *-- PosicoesResponse
    AnaliseResponse ..> ItemSensivel : response_model filtra campos
```

`original` (`detector.py:24-26`) é o texto **exatamente como o OCR leu**. Existe porque o valor normalizado (`joao@example.com`) pode não existir no documento; o front precisa da forma original para achar o retângulo.

---

## 6. Ciclo de vida da revisão no front

```mermaid
stateDiagram-v2
    [*] --> Detectado
    Detectado --> Selecionado: checkbox marcado
    Detectado --> Ignorado: checkbox desmarcado
    Selecionado --> Redigido: gerarArquivo
    Ignorado --> Baixado: dado sensivel permanece visivel
    Redigido --> Baixado
    Baixado --> [*]
```

Esse diagrama expõe o risco número 1 do sistema: **a decisão final é do usuário**, não do código (`web/src/App.ts:231-237`, `461-468`).

---

## 7. Decisões de design (com evidência)

| # | Decisão | Por quê | Evidência | Trade-off |
|---|---|---|---|---|
| 1 | `/api/analisar` não devolve o documento | A análise expõe só os itens; o original só volta redigido por `/api/censurar` | `api.py:221-234`; teste `test_api.py:70-71` | O front precisa enviar o arquivo de novo para gerar a versão censurada |
| 2 | Contrato fixo com `response_model` | Campo interno nunca vaza por acidente | `api.py:82-108`; `test_api.py:170-192` | Qualquer novo campo exige atualizar o modelo |
| 3 | Interseção regex ∩ Presidio | Reduz falso positivo em troca de perder casos que só um dos dois vê | `detector.py:34-101` | Recall depende dos dois concordarem |
| 4 | Leitura **única** do OCR para imagens | Antes eram até 6 chamadas ao Tesseract por imagem | `ocr_posicoes.py:1-6` (docstring), `41-58`; commit `966160c` | Escala/borda precisam ser desfeitas na saída (`ocr_posicoes.py:82-89`) |
| 5 | Cache LRU em memória por SHA-256 | OCR é caro; nada de PII em disco | `api.py:58,66-77,111-112,183-188`; `test_api.py:125-135` | Só para imagens; chave é por bytes, não por nome |
| 6 | Semáforo + fila com 503 | OCR/PDF são CPU-bound; sem limite, todas as requisições ficam lentas | `api.py:60-63,170-175,199`; `test_api.py:159-168,194-203` | Rejeita requisição em vez de enfileirar indefinitely |
| 7 | Valida assinatura (magic bytes) e usa só o basename | Extensão fornecida pelo cliente não é confiável | `api.py:115-135,147`; `test_api.py:94-99,116-123` | Formatos novos exigem nova regra |
| 8 | PDF é **rasterizado** no servidor antes de virar PDF de saída | Retângulo preto sobre a imagem garante que o texto não continue acessível embaixo | `censura.py:740-864`; `TesteCensura` | Perde camada de texto (não pesquisável) e aumenta o arquivo |
| 9 | Baseline chama a própria função da API | Evita que o gate aceite um item que a API descarta | `eval/baseline.py:159-178`; commit `85d90a8` | A métrica herda qualquer bug do detector |
| 10 | Gate único `ci/verificar.py` | Um comando decide merge: sintaxe, testes, recall ≥ 99%, FP ≤ 2, build/lint, pip-audit, Trivy | `ci/verificar.py:70-223` | Depende de ferramentas locais (npm, pip-audit, trivy) |
| 11 | Front sem JSX, só `createElement` | TypeScript puro, sem transformação de JSX no caminho | `web/src/App.ts:1-6`; `web/package.json` | Código de UI mais verboso |
| 12 | Supply chain fixada | Lock com hash SHA-256, `--require-hashes`, ações por SHA, SBOM, cosign, deploy por digest | `README.md`; commits `592432e`, `3870e82`, `0fc1e74` | Atualização de dependência vira evento explícito |

---

## 8. Pontos fortes

- **Privacidade por design:** o campo `texto` não existe no contrato (`test_api.py:70-71`).
- **Testes de segurança, não só de felicidade:** nome sanitizado, assinatura falsa, erro sem vazamento de caminho, semaphore liberado após falha, contrato sem campos extras.
- **Performance observável:** logs de duração de extração e detecção, sem PII (`api.py:203-219`).
- **Decisões rastreáveis no git:** a sequência de commits conta a história — segurança → resiliência → baseline → monorepo → release.
- **Correções de domínio bem documentadas:** CPF duplicado como RG (`detector.py:79-87`), cartão vs telefone com Luhn (`regex_parser.py:124-141`, `presidio_detector.py:114-119`), ruído de OCR no `@` (`regex_parser.py:11-20`).

---

## 9. Riscos e perguntas em aberto

1. **Timeout pode ser insuficiente.** O front aborta em 90 s (`web/src/App.ts:257`), mas `OCR_TIMEOUT` é 60 s **por chamada** e `analisar_imagem` faz duas chamadas (`ocr_posicoes.py:19,42-49`) → até ~120 s. No caminho PDF, `_ocr_imagem` não passa timeout algum (`ocr.py:51-57`). *Pergunta: o que acontece com o semaphore se o cliente aborta no meio do OCR?*
2. **Corpus não é versionado.** Sem `eval/corpus`, o gate avisa e segue (`ci/verificar.py:120-125`). CI verde pode significar "não medimos nada". *Pergunta: o runner de produção usa `--exigir-baseline`?*
3. **Lógica de colisão duplicada.** `detector.py:82-93` resolve CPF/RG e CNPJ/cartão; `regex_parser.py:220-226` tem `remover_colisoes`, usado só no baseline (`eval/baseline.py:291-292`). Duas implementações podem divergir.
4. **`from ... import *`** em `detector.py:3` e `presidio_detector.py:6` polui o namespace e atrapalha o "Find Usages" do PyCharm.
5. **spaCy é carregado no import do módulo** (`presidio_detector.py:8-20`), inclusive para `/api/saude`. *Cold start e memória por worker.*
6. **Nada é baixado sem escolha explícita.** `gerar` só chama `/api/censurar` quando há itens selecionados e o modo é `api` (`web/src/App.ts:277-328`); sem servidor, nenhum arquivo é gerado.
7. **Texto não é redigido.** Para `.txt`, `gerar` devolve o original e a tela avisa; a API recusa a censura de texto com `415` (C8). É um gap funcional explícito, não um bug escondido.

---

## 10. Validando no PyCharm (checklist)

- [ ] Abrir este `STUDY_NOTES.md` → preview Mermaid no painel direito.
- [ ] `Ctrl+Alt+H` em `identificar_dados_sensiveis` → conferir quem chama (API e baseline).
- [ ] `Alt+F7` em `extrair_evidencias` → ver os 3 consumidores.
- [ ] `Ctrl+Shift+T` em `api.py` → abrir `test_api.py`.
- [ ] `Alt+9` → Git tool window; fazer blame em `ocr_posicoes.py:1-6` e abrir o commit `966160c`.
- [ ] Debugar `test_api.TesteAnalise.test_texto_valido` (não `Shift+F9` em `api.py`) → ver §14.
- [ ] Rodar `python -m unittest -v test_api` (ou `docker compose exec api ...`).
- [ ] Tentar `python ci/verificar.py` e anotar quais avisos aparecem sem corpus local.

---

## 11. Próximos passos do estudo

1. Confirmar hipótese 1 com um teste de integração com `OCR_TIMEOUT=1`.
2. Ler `.github/workflows/release.yml` linha a linha e comparar com o gate local.
3. Verificar se `eval/corpus` existe em algum ambiente e rodar `--exigir-baseline`.
4. Medir tamanho do PDF antes/depois da rasterização com uma amostra real.
5. Preparar a apresentação: 1 slide de contexto, 1 de sequência, 3 decisões com trade-off, 3 riscos.

---

## 12. Observabilidade — como ver a API trabalhando

```bash
docker compose ps
docker compose logs -f api          # logs vivos do uvicorn
docker compose logs -f web          # Vite/HMR
docker compose exec api python -m unittest -v test_api
docker stats                        # CPU e memória durante OCR
```

Chamando a API direto (pule o front):

```bash
curl.exe -i http://localhost:8000/api/saude
curl.exe -i -F "arquivo=@teste.txt" http://localhost:8000/api/analisar
```

> No PowerShell, `curl` é alias de `Invoke-WebRequest`: use `curl.exe`.

Linhas que o código já emite (`api.py:203-219`):

```
extracao concluida em 412 ms (87 palavras)
deteccao concluida em 305 ms: regex=4 presidio=3 itens=2
```

### Lendo um log real

```
INFO: 127.0.0.1:47386 - "GET /api/saude HTTP/1.1" 200 OK
2026-11-26 19:25:23,203 INFO privacydocs extracao concluida em 2 ms (0 palavras)
2026-11-26 19:25:23,218 INFO privacydocs deteccao concluida em 15 ms: regex=7 presidio=5 itens=6
INFO: 172.19.0.3:50314 - "POST /api/analisar HTTP/1.1" 200 OK
```

- Dois formatos: o `INFO: ip - "METHOD ..."` é o **access log do uvicorn**; o `timestamp INFO privacydocs ...` vem do logger de `api.py:21-29`.
- `GET /api/saude` de **127.0.0.1** = HEALTHCHECK do próprio container (`Dockerfile:28-29`), não você.
- `POST` de **172.19.0.3** = veio do container `web` pela rede bridge (proxy do Vite). Request do host viria do gateway da rede.
- `2 ms (0 palavras)` = arquivo de **texto**, não imagem nem PDF: `extrair_texto` só fez `read_text()` (`ocr.py:90-91`) e `posicoes` é `None`.
- `itens=6` > `presidio=5`: pelo menos um item **não passou pelo Presidio**. O caminho explícito é `emails_reparados` (`detector.py:94-99`), sempre com `revisar=True`. Confirme no Response.
- Access log do POST aparece **depois** dos logs da aplicação porque o uvicorn escreve ao finalizar a resposta.
- Os timestamps (`,203` → `,218`)confirmam os `15 ms` de detecção.

### 🐛 Armadilha: `regex=7` é sempre 7

`len(evidencias)` em `api.py:216` conta as **chaves do dicionário**, não os valores achados. `extrair_evidencias` (`regex_parser.py:229-238`) devolve exatamente 7 chaves. Esse número é constante e enganoso. Para medir candidatos de verdade:

```python
regex_total = sum(len(v) for v in evidencias.values())
```

Experimento do cache: enviar **a mesma imagem duas vezes**. A 2ª deve mostrar extração em ~0 ms (`api.py:166-188`).

### Por que o arquivo enviado não aparece no disco

- `tempfile.TemporaryDirectory()` (`api.py:180`) cria em `/tmp` dentro do container e **apaga ao sair do `with`**.
- Em produção, `read_only: true` + `tmpfs /tmp` (`docker-compose.prod.yml:10-12`) reforçam: nada persiste.
- O cache é em memória do **processo uvicorn**. `docker compose exec api python -c "import api; ..."` abre **outro processo** e vê cache vazio — para observar estado vivo, use log no processo que está servindo.

### Log temporário (o compose monta `api.py` com `--reload`)

Inserir logo após `api.py:167`:

```python
    logger.info(
        "request: nome=%s ext=%s bytes=%d cache=%s",
        nome, extensao, len(conteudo),
        "HIT" if leitura is not None else ("MISS" if chave else "N/A"),
    )
```

Nunca logar o conteúdo do arquivo — os testes `test_api.py:137-157` garantem que nem erro interno vaza para o cliente.

---

## 13. Apresentação final — roteiro de 7 minutos

**Tese:** a separação API/front não é moda, é privacidade. O documento original nunca volta do servidor; só a versão já redigida.

### 0:00–1:00 — O problema (sem código)

Antes, anonimizar significava enviar o documento inteiro a um serviço e confiar que ele apagaria as cópias. Aqui a API devolve **onde** está o dado, nunca o dado no contexto do documento. Evidência: `test_api.py:70-71`.

### 1:00–2:00 — O mapa

Mostre o `flowchart` da seção 2. Frase: *"Quatro módulos, um contrato, um dono da decisão: a API detecta e redige; o navegador só mostra a prévia."*

### 2:00–3:30 — O fluxo real

DevTools no `localhost:5173` → `POST /api/analisar` → aba Response. Mostre os 6 itens e o `revisar: true` no e-mail.

### 3:30–5:00 — Três decisões com trade-off

1. **Interseção regex ∩ Presidio** — menos falso positivo, mais perda de recall (`detector.py:34-101`).
2. **Leitura única do OCR** — de até 6 chamadas para 2 (`ocr_posicoes.py:1-6`; commit `966160c`).
3. **PDF rasterizado** — nada de texto acessível embaixo do retângulo; custo: arquivo maior e não pesquisável (`App.ts:538-583`).

### 5:00–6:00 — A descoberta (momento maestria)

Mostre o log real:

```
deteccao concluida em 41 ms: grupos_regex=6 candidatos_regex=6 presidio=5 itens=6
```

Três frases:

> "O log dizia `regex=7`. Desconfiei: 7 é o número de chaves do dicionário, não de detecções. Troquei por grupos e candidatos — caiu para 6."

> "Tínhamos 6 itens e só 5 entidades do Presidio. A diferença é o e-mail reparado: o OCR leu `(D` no lugar do `@`, e o detector aceita por regex puro com `revisar: true`."

> "O ofício detectado não entra no baseline (`eval/baseline.py:175`). O gate mede CPF, CNPJ, cartão, RG e e-mail — mas não mede esse tipo."

### 6:00–7:00 — Crítica e pergunta final

- Corpus não versionado: CI pode passar sem medir recall (`ci/verificar.py:120-125`).
- Front aborta em 90 s (`App.ts:257`) contra até 2×60 s de OCR (`ocr_posicoes.py:19,42-49`).
- **Pergunta para encerrar:** *"Vocês medem recall do número de ofício? E o que acontece com o semáforo se o cliente desiste no meio do OCR?"*

### Fallback se a demo ao vivo falhar

Print do log + screenshot da Response. Nada de "acho que funciona": evidência guardada.

### O que NÃO fazer

Não ler código em voz alta. Não dizer "o Copilot achou". Não prometer que o texto é redigido — ele só é sinalizado (`App.ts:478-481`).

---

## 14. Debug no PyCharm — como ler a tela

### Por que o `Shift+F9` em `api.py` não parou

O console mostrou:

```
debugpy listening on 127.0.0.1:64990
Python 3.13.14 ... on win32
```

- `64990` é a porta do **debugger do PyCharm**, não a da API (8000).
- `win32` é o seu Windows. O uvicorn que atende o upload roda em **outro processo, dentro do Linux do container**.
- `api.py` só **define** `app` e funções. Ninguém chama `analisar()` ao importar → o breakpoint nunca é avaliado.

Por isso `Threads & Variables` ficou vazio: ele só é preenchido quando a execução está **suspensa**.

### Onde o breakpoint aparece

| Painel | Aparece? |
|---|---|
| Gutter do editor (bolinha ao lado do número da linha) ✅ vermelho = ativo | sim |
| `Ctrl+Shift+F8` → View Breakpoints | sim |
| `Threads & Variables` | **só quando a execução parou** |

Pare a sessão inútil com `Shift+F5`.

### Ambiente local pronto (Windows + Python da Microsoft Store)

O `python -m venv` falha porque o `venvlauncher.exe` está dentro de `WindowsApps` (protegido). Usei `virtualenv`, que contorna isso. O lock também é Linux-only: `uvloop` foi removido e o install rodou com `--no-deps` (todas as dependências já estão listadas no lock).

Interpretador do PyCharm:

```
C:\Users\felps\Documents\redator-de-dados-sensiveis\.venv\Scripts\python.exe
```

`Ctrl+Alt+S → Project → Python Interpreter → Add Interpreter → Add Local → Existing`.

### Debug que para com certeza: o teste

O `TestClient` chama `analisar()` **no mesmo processo**, então o breakpoint dispara:

1. Coloque o breakpoint em `evidencias = extrair_evidencias(texto)` (`Ctrl+F` → `inicio_deteccao`; as linhas mudaram após `contar_evidencias`).
2. Abra `test_api.py` → botão direito em `test_texto_valido` → **Debug**.
3. `Threads & Variables` enche com `analisar → _run_sync_endpoint → anyio → ...`.
4. Na aba **Variables**: `nome`, `extensao`, `conteudo`, `chave`, `leitura`, `texto`. `evidencias` **ainda não existe** — nasce na linha onde você parou (o mesmo erro de escopo de antes, visto ao vivo).
5. `F8` executa a linha → `evidencias` aparece.
6. `Alt+F8` → `(time.perf_counter() - inicio) * 1000` → tempo de **extração**.
7. Mais 3× `F8` → `Alt+F8` → `(time.perf_counter() - inicio_deteccao) * 1000` → tempo de **detecção**.
8. `F9` libera a requisição.

Atalhos: `F8` step over · `F7` step into · `Shift+F8` step out · `F9` resume · `Alt+F8` evaluate · `Ctrl+F8` toggle breakpoint.

### Alternativa sem debugger: `pdb`

O `TestClient` executa `analisar()` numa **thread do anyio**, e o `pdb` só instrumenta a thread atual. Por isso é preciso propagar o trace para novas threads:

```powershell
.\.venv\Scripts\python.exe -m pdb -c "b C:\Users\felps\Documents\redator-de-dados-sensiveis\api.py:222" -m unittest test_api.TesteAnalise.test_texto_valido --quiet
```

No primeiro prompt `(Pdb)`:

```
!import threading, sys; threading.settrace(sys.gettrace())
c
```

O `!` executa Python de verdade; `sys.gettrace()` devolve a função do próprio pdb. Depois disso o breakpoint em `api.py:222` (`evidencias = extrair_evidencias(texto)`) dispara.

Comandos úteis no prompt:

| Comando | Efeito |
|---|---|
| `p expressao` | imprime o valor (`p texto`, `p len(evidencias)`) |
| `n` | executa a linha e vai para a próxima (step over) |
| `s` | entra na função (step into) |
| `c` | continua até o próximo breakpoint / fim |
| `w` | mostra a pilha de chamadas |
| `l` | lista o código ao redor |
| `q` | sai (use **só depois** do teste terminar) |

Sequência no breakpoint:

```
p nome                                      # 'teste.txt'
p extensao                                  # '.txt'
p len(conteudo)                             # 50
p chave                                     # None (texto não tem cache)
p texto                                     # 'CPF: ...'
p len(evidencias)                           # NameError — ainda não nasceu
n                                           # executa a linha
p len(evidencias)                           # 7 (são 7 chaves!)
p (time.perf_counter() - inicio) * 1000     # tempo de extração
n
n
n
p (time.perf_counter() - inicio_deteccao) * 1000   # tempo de detecção
c                                           # deixa o teste terminar
```

Se der `q` no meio da requisição, o `anyio` propaga `BdbQuit` e o teste falha — não é bug do código.

Forma mais simples (modifica o arquivo): colocar `breakpoint()` direto em `api.py:222` e rodar o teste normal. **Remova depois**, senão o uvicorn do Docker também vai parar no upload.

### `pdb` dentro do container

Com `breakpoint()` no `api.py` montado (o `--reload` pega):

```bash
docker compose attach api
```

Faça o upload e no terminal:

```
p texto
p len(conteudo)
c
```

Para soltar sem matar o container: `Ctrl+P`, depois `Ctrl+Q`.

### Verificação local já feita

```bash
.\.venv\Scripts\python.exe -m unittest -v test_api.TesteMetricaDeLog test_api.TesteAnalise.test_texto_valido
# Ran 3 tests ... OK
```

> No Windows, `tqdm` pode avisar que falta `colorama` — é opcional. Os testes de imagem que chamam Tesseract exigem o binário instalado; os testes de texto não.

### 🛑 Erro do debugger com spaCy/Cython (Python 3.13)

Ao dar Debug no teste, o runner morre antes de rodar:

```
AssertionError: <code object _call_with_frames_removed ...> != <code object PyInit_multitask ... file "spacy/pipeline/multitask.pyx">
KeyError: (1, '...spacy\\pipeline\\multitask.pyx', <code object PyInit_multitask ...>)
```

Não é erro do seu código: é o `debugpy` do PyCharm usando `sys.monitoring` (PEP 669) em cima de módulos **Cython (`.pyx`)** do spaCy no Python 3.13. Fora do debugger o mesmo teste passa.

**Contorno:** desligar o `sys.monitoring` do debugger.

`Run → Edit Configurations...` → selecione a config de unittest do `test_texto_valido` → **Environment variables** → `+`:

```
PYDEVD_USE_SYS_MONITORING = 0
```

Aplique e rode o Debug de novo. O valores aceitos pelo `pydevd_constants.py:207-220` são `0`, `false` ou `no` (maiúsculas não importam).

Se a config não aparecer na lista, crie uma: `+ → Python tests → Unittest`, Target = `test_api.TesteAnalise.test_texto_valido`, e adicione a variável antes de salvar.

> Isso **não** muda a aplicação: só a forma como o PyCharm instrumenta o processo. O container e o `python -m unittest` normal continuam iguais.

---

## 15. Hotfixes de estabilização (branch `hotfix/scanner-estabilizacao`)

Oito commits de hotfix, um por item, mais o item 11 (OCR com timeout/limites), cada um com teste de regressão escrito **antes** da correção e confirmado falhando, seguido de `python ci/verificar.py --web web` passando (`recall=99% fp=2`). Nenhum push nem PR foi feito nesta rodada; a tag `v1.0.0` em `0fc1e74` permanece intocada.

| Item | O que corrigia | Arquivos | Teste de regressão |
|---|---|---|---|
| 1 | Módulos novos (`censura.py`, `dominios.py`, `perfis.py`) não eram copiados na imagem nem no volume de dev | `Dockerfile`, `docker-compose.yml`, `ci/test_dockerfile.py`, `ci/verificar.py` | `TesteImagemDaApi` |
| 2 | OCR não rodava em scan que ainda tem texto nativo no rodapé | `ocr.py`, `test_api.py` | `TesteExtracaoDeTexto` |
| 3 | Upload grande recebia 422 em vez de 413; Nginx sem `client_max_body_size`; front sem mensagem de 413 | `api.py`, `web/nginx.conf`, `web/vite.config.ts`, `web/src/lib/redactor/api.ts`, `test_api.py`, `ci/test_workflows.py` | `TesteLimiteDeCorpo`, `TesteConfiguracaoDoProxy` |
| 4 | CNPJ alfanumérico (`12.ABC.345/01DE-35`) era destruído pelo mapa de OCR | `regex_parser.py`, `test_api.py` | `TesteCnpjAlfanumerico` |
| 5 | Palavras como "pelo"/"revisar"/"modelo" serviam de contexto de bandeira de cartão | `regex_parser.py`, `test_api.py` | `TesteContextoDeCartao` |
| 6 | Arquivos de texto só liam UTF-8; bytes inválidos não eram rejeitados com 400 | `ocr.py`, `api.py`, `test_api.py` | `TesteDecodificacaoDeTexto` |
| 7 | Sem teto de itens/dados em `/api/censurar`; MIME vinha do `content-type` do cliente | `api.py`, `test_api.py` | `TesteLimitesDeCensura` |
| 8 | Dados confirmados por regex/Presidio vazavam para o provedor de IA | `ia_contexto.py`, `api.py`, `test_api.py` | `TesteMascaramentoParaIa` |
| 11 | ORC sem timeout, sem teto de páginas/pixels e 4 chamadas ao Tesseract por imagem | `ocr.py`, `test_api.py`, `.github/workflows/ci.yml` | `TesteOcrLimites` |
| 12 | Corpo chunked sem `Content-Length` não era limitado e chegava ao parsing | `api.py`, `test_api.py`, `README.md` | `TesteLimiteDeCorpo` |
| 13 | `Content-Disposition` usava o nome cru do cliente, sem higienização | `api.py`, `test_api.py`, `README.md` | `TesteContentDispositionSeguro` |
| 14 | Nginx anunciava a versão, não enviava headers de segurança e não limitava requisições por IP | `web/nginx.conf`, `ci/test_workflows.py`, `README.md` | `TesteConfiguracaoDoProxy` |
| 15 | API publicada em todas as interfaces no compose de produção, burlando o Nginx | `docker-compose.prod.yml`, `ci/test_dockerfile.py`, `README.md` | `TesteComposeDeProducao` |
| 16 | `.idea/` não estava no `.gitignore` da raiz (só o `workspace.xml`, ignorado dentro da pasta) | `.gitignore`, `ci/test_dockerfile.py`, `README.md` | `TesteGitignore` |
| 17 | `git archive` não tinha barreira para `.env*`, `.idea/` e `eval/` se esses caminhos entrassem no índice | `.gitattributes`, `ci/test_dockerfile.py`, `README.md` | `TesteAtributosDeExportacao` |
| 18 | Página escaneada copiada sem caixa era verificada só por `extract_text()` (vazio em scan) e `all(encontrados)` exigia o item em ao menos uma página, não em todas | `censura.py`, `test_api.py`, `README.md` | `TesteVerificacaoDePaginaEscaneada` |
| 19 | `MAX_PIXELS_PAGINA` comparava pontos com pixels, `censura.py` chamava o Tesseract sem timeout e o `TEMPO_TOTAL` citado em `ocr.py` não existia | `prazo.py`, `ocr.py`, `ocr_posicoes.py`, `censura.py`, `api.py`, `test_api.py`, `README.md`, `docker-compose.prod.yml` | `TestePrazoTotalDoOcr` |
| 20 | Texto de até 20 MB seguia inteiro para Presidio/spaCy (E088 acima de 1 M) e para o provedor de IA | `ocr.py`, `presidio_detector.py`, `api.py`, `ia_contexto.py`, `web/src/lib/redactor/api.ts`, `test_api.py`, `README.md` | `TesteLimiteDeTexto` |
| 21 | Página copiada podia ser devolvida com o dado intacto quando o OCR local não via a ocorrência que o extrator vira; a verificação final reunia o texto de todas as páginas | `censura.py`, `test_api.py`, `README.md` | `TesteOcorrenciasPorPagina` |
| 22 | Backend não reconhecia CEP, CNH, título nem PIS/NIS; números soltos poderiam virar documento se os padrões fossem largos | `regex_parser.py`, `presidio_detector.py`, `detector.py`, `dominios.py`, `test_api.py`, `README.md` | `TesteNovosTiposDeDocumento` |
| 23 | NER local (PERSON/LOCATION) não era exposto; colocá-lo em `itens` contaria ~198 FPs no corpus e quebraria o gate | `presidio_detector.py`, `detector.py`, `api.py`, `web/src/lib/redactor/types.ts`, `web/src/App.ts`, `test_api.py`, `README.md` | `TesteCampoDeRevisao` |
| 24 | CPF inválido era descartado silenciosamente; sem rótulo, 59 números de protocolo do corpus virariam sugestão de CPF | `regex_parser.py`, `detector.py`, `test_api.py`, `README.md` | `TesteCpfInvalidoParaRevisao` |
| 25 | Faltava um entregável de governança para DPO com isolamento, PDF escaneado, auditoria/retensão/apagamento e marcos de aprovação | `PLANO_DPO.md`, `README.md`, `STUDY_NOTES.md` | documental |

**Itens adicionais fechados nesta rodada (não estavam na lista original de oito):**

- **Span de dados confirmados** (`api.py:spans_confirmados`): `re.finditer` cobre todas as ocorrências de um dado repetido, e para CNPJ normalizado varre `PADRAO_CNPJ` + `PADRAO_CNPJ_RUIDOSO` sobre o texto, normalizando cada match para comparar com o dado confirmado. Fecha o vazamento para o provedor quando o mesmo dado aparece mais de uma vez.
- **Email seguido de ponto final** (`regex_parser.py:PADRAO_EMAIL`): lookahead passou de `(?![\w.-])` para `(?![\w-]|\.[\w-])`, permitindo ponto final isolado sem quebrar domínios compostos como `.com.br`.
- **CI: fontes do sistema** (`.github/workflows/ci.yml`): `fonts-dejavu-core` e `fonts-freefont-ttf` instaladas no runner Ubuntu para que as imagens de teste geradas com `DejaVuSans.ttf` e `Arial` sejam renderizadas corretamente.

**Gate após todos os itens:** `python ci/verificar.py --web web` → `exit=0`, **TODAS AS VERIFICAÇÕES PASSARAM**, 109 testes, `recall=99% fp=2`.

Não houve push nem PR nesta rodada. Após o push da branch, revisar os itens remanescentes da lista anterior (organização de zips).

**Rodada com push autorizado:** os itens acima foram enviados em `hotfix/scanner-estabilizacao`, incluindo `test: torna OCR dos testes deterministico no Linux` (testes de OCR estáveis no Ubuntu) e `fix: limita corpo chunked sem Content-Length` (middleware conta os bytes recebidos e responde `413` antes do parsing quando não há `Content-Length`, inclusive com multipart válido). O item 12 teve teste de regressão escrito antes da correção, confirmado falhando com `200`, e passando com `413` depois. O item 13 higieniza o nome do download: decodifica percentuais, descarta caminhos, controle, aspas e `;`, limita o tamanho e envia `filename=` ASCII com `filename*=UTF-8''...`; os testes confirmaram delimitadores e nome longo falhando antes da correção e unicode quebrando o TestClient; a checagem de delimitadores cobre PNG, JPEG e PDF, já que os três formatos usam o mesmo helper de cabeçalho. O item 14 esconde a versão do Nginx, adiciona os headers de segurança com `always` e cria duas zonas de `limit_req` por IP (`api` 10 r/s burst 20, `geral` 30 r/s burst 60, `429` no excesso); os testes estáticos falharam antes da alteração e passaram depois. Como o daemon Docker não estava disponível localmente, `nginx -t` não pôde ser executado; o gate passou a verificar o balanceamento das chaves e o término das diretivas. Não foi adicionado HSTS porque o container escuta HTTP e o cabeçalho cabe à camada TLS. O item 15 liga a publicação da API ao loopback (`127.0.0.1:${API_PORT}:8000`), mantendo o acesso externo somente pelo Nginx; o teste falhou antes com `${API_PORT:-8000}:8000` e passou depois, e o compose de release foi conferido para não sobrescrever a porta. O item 16 adiciona `.idea/` ao `.gitignore` da raiz; o teste falhou antes e passou depois, e `git status` deixou de listar a pasta. O item 17 cria `.gitattributes` com `export-ignore` para `.env*`, `.idea/` e `eval/`; o teste usa um repositório temporário com um `.env` fictício e provou o negativo (sem as regras o zip trazia os três caminhos) e o positivo (com as regras, só `.gitattributes` e `api.py`). O item 18 fecha a verificação cega de páginas escaneadas copiadas: o texto de verificação passou a incluir OCR dessas páginas e, se uma página com imagem não produz palavra alguma e não está em branco, `censurar_pdf` levanta `CensuraNaoVerificadaError` (422) em vez de copiar às cegas. Os três testes de regressão falharam antes da correção e passaram depois; `all(encontrados)` permanece como "o item aparece em ao menos uma página", pois a garantia correta é por página, não por documento. O item 19 fecha quatro vetores de DoS no OCR. O teto de pixels agora converte pontos para pixels rasterizados a 300 DPI antes de chamar `to_image`; uma página de 3464×3464 pt passava no teto antigo (12 Mpt²) e virava ~208 Mpx — o teste falhava antes com `ValueError not raised` e passou com rejeição sem rasterizar. `prazo.py` centraliza `TEMPO_TOTAL_OCR` (60 s por requisição, por thread), `TESSERACT_TIMEOUT` (30 s por chamada) e o adaptador `chamar_tesseract`, usado por extração, posições e censura; os testes provaram a ausência de `timeout` em `_palavras_ocr` e `_verificar_raster` antes da correção e a presença depois. As rotas `/api/analisar` e `/api/censurar` passaram a ser embrulhadas por `_com_prazo`, que devolve `408` quando o orçamento se esgota — antes do abort de 90 s do front, sem devolver arquivo e sem liberar o slot do semáforo só na Timeout do navegador. O comentário que citava um `TEMPO_TOTAL` inexistente foi substituído pela referência real. O item 20 confirma o diagnóstico localmente: `motor_nlp.nlp['pt'].max_length` é `1 000 000` e um texto de 1 000 001 caracteres realmente levantava `ValueError [E088]` no `analisador.analyze`. `MAX_CARACTERES_TEXTO` (padrão `900 000`) passou a ser checado em `ocr.extrair_texto` — arquivos de texto, PDFs e OCR de imagem — e de novo em `presidio_detector.analisar_texto`, para que nenhuma rota chegue ao spaCy com texto livre. A API traduz o erro em `413` com o motivo, e o front passou a ler o `detail` do JSON em vez de sempre dizer "limite de 20 MB" (o `413` do Nginx continua em HTML e cai no fallback da mensagem genérica). Com a IA ligada, `IA_MAX_CARACTERES` (padrão `20 000`) limita o prefixo enviado ao provedor depois do mascaramento dos confirmados; o cache é calculado sobre o texto já cortado, então limites diferentes não colidem. Os quatro testes de regressão falharam antes da correção (chegavam ao spaCy, extraíam texto sem teto e enviavam o texto inteiro) e passaram depois. O item 21 fecha o vazamento das páginas copiadas. Antes, `encontrados` só provava que o item aparecia em alguma página, e a prova final juntava o texto de todas: uma página 2 com o dado no texto extraído, mas cujo OCR local não o via, era copiada sem tarja e o arquivo saía com o dado intacto. Agora cada página é checada isoladamente contra três fontes — texto extraído com marcadores `[Página N]`, texto nativo e palavras do OCR — e toda ocorrência vista precisa ter caixa correspondente; um trecho partido em linhas exige uma caixa por segmento. A verificação final também passou a ser por página e nomeia a página na falha, em vez de acusar o documento inteiro. Os dois testes de regressão falharam antes (`CensuraNaoVerificadaError not raised` e mensagem sem "Página 2") e passaram depois, sem afetar os testes de scan existentes. Nenhum PR foi criado; a tag `v1.0.0` permanece intocada.

O item 22 estende o pipeline determinístico com CEP, CNH, título e PIS/NIS. A regra foi escolhida para não trocar recall por falso positivo: CEP só entra sem rótulo quando vem hifenizado, e os outros três documentos exigem rótulo explícito. Os mesmos `PADRAO_*` alimentam regex e Presidio, então a confirmação continua sendo interseção das duas camadas; quando o valor é idêntico a um CPF confirmado, o CPF prevalece, como já acontecia com RG, telefone e PIX. Os quatro testes falharam antes da correção (tipos ausentes e domínio caindo em `sensivel`) e passaram depois. O gate seguiu em `99% / 2 FP`.

O item 23 cria o campo `revisar` na resposta de `/api/analisar`, separado de `itens` e do baseline. O NER local do pacote de idioma já instalado devolve `NOME_PESSOA` e `LOCALIZACAO` com `revisar: true` e `selecionar_por_padrao: false`; nada de provedor, modelo ou chave sai na API. A escolha do campo separado veio da medição: 198 entidades nas 60 imagens do corpus, que virariam FPs se entrassem na lista confirmada. `identificar_dados_sensiveis` só popula `revisar` quando chamado com `com_revisar=True` (a rota de análise); baseline e censura seguem com o padrão `False` e não pagam pelo NER. O front junta as duas listas na exibição, mas força as sugestões a ficarem desmarcadas. Os três testes falharam antes (campo ausente e `Relatorio` sem atributo) e passaram depois, com o gate em `99% / 2 FP`.

O item 24 acrescenta ao campo `revisar` o CPF reprovado no dígito verificador, mas só quando há rótulo explícito (`CPF`, `cadastro de pessoa física` ou `contribuinte`). Isso foi medido no corpus: 59 números de 11 dígitos sem rótulo passariam na checagem estrutural e virariam ruído. O primeiro teste usou `123.456.789-09`, que é um CPF **válido** — corrigi para `123.456.789-00` antes de registrar a regressão. O teste falhou antes (lista vazia) e passou depois: o inválido rotulado aparece em `revisar` desmarcado, o válido segue confirmado e o protocolo sem rótulo não vira CPF. Gate final em `99% / 2 FP`, com 151 testes da API.

O item 25 organiza a conversa com o DPO em `PLANO_DPO.md`: fases A–E com critérios de aceite, marco mínimo para piloto controlado e marco para uso empresarial irrestrito. A versão 1.1 consolida a auditoria técnica do Copilot: sanitização real de PDF e validação pós-redação viram bloqueantes (C9/C10), entram hardening contra PDF malicioso/imagem gigante, consentimento por documento para IA externa, testes de fuzzing/segurança/performance, separação de camadas e configuração fail-fast. Também corrige pontos desatualizados da auditoria: o envio à IA já é mascarado, e CEP/CNH/título/PIS-NIS/NER/CPF inválido já foram implementados. A versão 1.2 registra que a IA futura será licenciada: a substituição do adaptador não pode alterar o contrato (`origem: "contexto"`, nunca pré-marcada), deve preservar mascaramento/timeout e exige licença/DPA aprovados; o release só recebe tag nova depois dos gates, sem mover `v1.0.0`. A documentação deixa explícito o que ainda não pode ser apresentado como conformidade (auth, autorização, auditoria persistente, retenção/apagamento formal, corpus real versionado, sanitização validada, modo multi-tenant). O README passa a linkar o plano sem transformá-lo em relatório de conformidade.

O item 26 inicia a fase A pelo bloqueante A1. Antes da correção, confirmei que C9/C10 já estavam implementados e verdes (TesteHigienePdf e TesteOcorrenciasPorPagina), então não refiz esse trabalho. A regressão de A1 foi escrita primeiro: os testes falharam porque o Nginx só escutava HTTP e o compose publicava uma única porta. A correção cria dois servidores no Nginx (80 -> 8080 redireciona para HTTPS; 443 -> 8443 com TLS 1.2/1.3), monta `fullchain.pem`/`privkey.pem` de TLS_CERT_DIR fora do repositório, adiciona HSTS e ajusta CORS_ORIGINS para https://. O .gitignore passa a ignorar certs/. O README documenta a nova invocação. O gate ficou verde com 99% / 2 FP; docker compose config validou as duas portas e o volume de certificados. `nginx -t` foi executado com sucesso depois: daemon disponível, certificado temporário autossinado gerado no container e host `api` resolvido apenas para o teste (`syntax is ok` / `test is successful`).
A versão 1.3 retira a IA licenciada do escopo técnico: a DPO conduz escolha e contratação, enquanto o time mantém apenas o adaptador isolado, o padrão `IA_CONTEXTO=0` e o contrato estável (`origem: "contexto"`, nunca pré-marcada). O plano deixa de exigir troca de adaptador como gate e registra A1 como concluído em `1cd5971`.
O item 27 fecha A2. O teste de regressão falhou antes porque o compose ainda publicava `127.0.0.1:${API_PORT:-8000}:8000`; a correção remove `ports` do serviço `api`, deixa a porta 8000 restrita à rede interna do Compose e confirma que o compose de release não reintroduz publicação. O README deixou de documentar `API_PORT`. O gate foi rerodado após a alteração.
O item 28 fecha A5. A regressão foi escrita antes da correção e provou quatro falhas: o OCR reaproveitava o resultado do mesmo PNG (`api._cache`), a IA reaproveitava sugestões (`ia_contexto._cache`), a resposta tardia da IA voltava na chamada seguinte e os atributos de cache existiam. A correção remove os dois caches, recalcula OCR e sugestões a cada requisição e descarta resposta que chega depois de `IA_TEMPO_TOTAL`. O helper de testes passou a espiar `_texto_para_ia` em vez da chave de cache, preservando a prova de que o payload enviado ao provedor continua mascarado. Os 152 testes da API passaram; o gate será rerodado antes do commit.
O item 29 fecha A6/A8. A regressão falhou antes porque não havia `_temporario_da_requisicao`, `BASE_TEMPORARIA` nem rotina de limpeza de órfãos. A correção centraliza os temporários em `privacydocs/`, cria um namespace `req-` por upload com `0700`, apaga em sucesso/falha pelo context manager e remove diretórios mais velhos que `TEMP_TTL_SEGUNDOS` no startup e no encerramento graceful. `nginx -t` também foi finalmente executado no container oficial com certificado temporário autossinado e host `api` resolvido só para o teste: `syntax is ok` e `test is successful`.
O item 30 inicia a fase B com B1. A regressão foi escrita antes da correção e provou que `/api/analisar` e `/api/censurar` aceitavam requisições sem credencial, que não havia falha fechada sem configuração e que os proxies não injetavam token. A correção exige `Authorization: Bearer` nas duas rotas de documento, compara tokens com `hmac.compare_digest` e devolve `503` se nenhum `AUTH_TOKEN_*` estiver configurado. `/api/saude` permanece público para o healthcheck. O token vive no processo do Vite (proxy de dev) e no container do Nginx (`envsubst` sobre `nginx.conf.template`), nunca no bundle do navegador; o compose de produção exige `API_AUTH_TOKEN` e falha antes de subir se ele não existir.
O item 31 fecha B2. A regressão provou que um token válido qualquer acessava tanto `/api/analisar` quanto `/api/censurar`. A correção devolve os perfis do token na autenticação e usa dependências por rota: `analisar` para análise, `censurar` para geração do arquivo e `auditar` reservado para a trilha. Um token sem o perfil correspondente recebe `403`; o mesmo valor pode acumular perfis se aparecer em mais de uma variável `AUTH_TOKEN_*`. Os testes com tokens separados falharam antes e passaram depois, e os testes anteriores de B1 continuaram verdes.
O item 32 corrige uma regressão do item 29 que só aparecia no Linux: o teste lia o modo do diretório temporário depois que o contextmanager já o havia apagado. No Windows a checagem de permissão era pulada, então o gate local passava; no CI do GitHub, `caminho.stat()` levantava `FileNotFoundError` e derrubava o job `verificar`. A permissão passou a ser capturada dentro do contexto, enquanto o diretório ainda existe, e a asserção de exclusão continua depois. A falha foi reproduzida em container Linux antes da correção e o gate completo passou depois.
O item 33 fecha B3. A regressão foi escrita antes da correção e provou cinco falhas: nenhum logger `privacydocs.auditoria` existia, o módulo `auditoria` não existia e as duas rotas não registravam evento. A correção cria `auditoria.py`, emite um JSON por requisição com timestamp, id de correlação opaco, tenant de `AUDIT_TENANT`, extensão, tamanho, páginas, contagens por tipo, decisão, duração e status, e usa um middleware externo para cobrir inclusive negativas de autenticação. Nome de arquivo, valores detectados e tipo fora do vocabulário nunca entram no evento: o sanitizador substitui qualquer rótulo inesperado por `OUTRO`. Os campos de página vêm dos marcadores do OCR quando há OCR; no caminho sem seleção, as páginas são contadas diretamente do PDF. `Dockerfile` e `docker-compose.yml` passaram a incluir o módulo novo, exigido pela guarda de imports locais. Os 170 testes da API e o gate completo passaram.
O item 34 fecha a parte técnica de B4. A regressão foi escrita antes da correção e provou quatro falhas: não havia rotina periódica de limpeza, o compose de produção não rotacionava logs e não fixava TTL/unidade da trilha. A correção acrescenta um thread daemon que reaplica o TTL a cada `LIMPEZA_INTERVALO_SEGUNDOS` sem reinício nem novo upload, e configura `logging` com rotação de 10 MiB por 3 arquivos para API e proxy, além de `AUDIT_TENANT`, `TEMP_TTL_SEGUNDOS` e `LIMPEZA_INTERVALO_SEGUNDOS` explícitos. O compose de release foi verificado como não sobrescrevedor da retenção. `PLANO_DPO.md` ganhou uma minuta de retenção com os valores propostos, explicitamente aguardando assinatura do DPO: a parte de política formal continua externa ao código.
O item 35 fecha B5 conforme decisão revisada: cabeçalho `X-Correlation-Id` somente em `/api/censurar`, id gerado sempre no servidor e nenhuma alteração na interface. A regressão falhou antes porque a resposta não trazia o cabeçalho e o evento não tinha `perfil`, `itens_solicitados`, `itens_censurados` nem `modos`; um quarto teste garantiu que `/api/analisar` e `/api/saude` continuassem sem o cabeçalho. O middleware passou a injetar o mesmo id do evento também nas respostas de erro, e o endpoint agora registra perfil validado, contagens e modos aplicados, sem valor selecionado. Verifiquei na Starlette instalada que modificar `resposta.headers` depois de `call_next` chega ao cliente, então não foi preciso reescrever o middleware como ASGI puro.
O item 36 fecha B6 conforme as decisões revisadas: memória com cadeia de hash, consulta `GET /api/auditoria?limite=100` e nenhum evento para a própria consulta. A regressão provou sete falhas: rota inexistente para os perfis `auditar`, `analisar` e anônimo, além de ausência de `consultar`, de cadeia e de descarte do buffer. A correção acrescenta em `auditoria.py` um segmento append-only com `seq` monotônico e hash SHA-256 encadeado, verificação `integro` e teto `AUDIT_MAX_EVENTOS`; a rota usa `auditar_perfil`, limita `limite` entre 1 e 1000 e não entra em `ROTAS_AUDITADAS`. Ficou registrado que cadeia em memória detecta alteração, mas não é imutabilidade: o histórico durável continua no coletor de logs e storage WORM/SIEM depende de decisão externa.
O item 37 fecha C1 com as três decisões confirmadas: opt-in para texto nativo, regra aplicada à extração e à censura, e guarda da configuração no CI. A regressão falhou antes em cinco pontos: quatro testes da API (PDF 100% nativo não chamava OCR, texto nativo entrava com e sem opt-in, e a censura chamava `_palavras_nativas` mesmo com a regra desligada) e a guarda do compose, que não tinha `PDF_TEXTO_NATIVO`. A correção substitui a heurística `COBERTURA_IMAGEM_MINIMA` por OCR obrigatório em toda página, lê `PDF_TEXTO_NATIVO` a cada chamada (padrão `0`) e aplica a mesma regra em `censurar_pdf`. Dois testes que dependiam de PDF nativo passaram a ligar o opt-in explicitamente: o CNPJ alfanumérico e o e-mail quebrado. A saída das páginas sem alvo não foi alterada e continua em C9/C10. O gate de recall não foi tocado: o baseline usa imagens, não PDFs nativos.
O item 38 fecha C2: os parâmetros de OCR passam a vir de um arquivo versionado, `config/ocr.json` (idioma, DPI alvo, timeout por página, OEM/PSM e pré-processamento), lido uma vez por processo em `ocr.carregar_configuracao()`. `ocr_posicoes.py` e `censura.py` deixam de repetir literais e importam de `ocr.py`, com `ocr.configuracao_tesseract(psm)` montando as flags do Tesseract. A regressão falhou antes em sete pontos: seis testes novos sem `carregar_configuracao`, `IDIOMA`, `PREPROCESSAMENTO` e `configuracao_tesseract`, e a guarda do CI, que não via `config/ocr.json` no `COPY` nem no volume do compose. O teste de repetibilidade lê o mesmo PDF escaneado duas vezes e exige saída idêntica. O arquivo entra na imagem e no volume de desenvolvimento; o `docker build` completo foi executado antes do commit.
O item 39 atende ao item 1 do endurecimento: fechar `GET /api/auditoria` no proxy público. A regressão falhou antes em dois pontos: nenhum `location = /api/auditoria` existia (0 em vez de 2) e a requisição real ao Nginx de produção devolvia `200` do backend falso para `/api/auditoria`. A correção transforma o servidor HTTP em `location / { return 301 ... }` com um `location` exato devolvendo `404` antes dele, e acrescenta o mesmo bloco no servidor TLS; em nenhum dos dois há `proxy_pass` nem `proxy_set_header`, então o token de serviço injetado nunca vira credencial de leitura da trilha. `ci/test_nginx.py` sobe a imagem fixada por digest do Nginx de produção com um backend falso na alias `api`, gera certificado autoassinado fora do repositório e faz requisição TLS de verdade: `404` em `/api/auditoria`, `200` em `/api/saude` e `200` na página inicial. `ci/verificar.py` passou a rodar esse módulo.
O item 40 fecha o item 2 do endurecimento: o destino do redirect HTTPS. A regressão falhou antes em cinco pontos — o compose publicava TLS em `5173:8443` enquanto o `301` apontava para `https://$host` (443 inexistente), não havia `HTTPS_PORT` no serviço `web`, o template não injetava a porta, o `entrypoint` só passava `API_AUTH_TOKEN` ao `envsubst` e o `CORS_ORIGINS` de produção presumia Origin com porta de dev. A correção publica `80:8080` e `443:8443` por padrão, passa `HTTPS_PORT=${WEB_PORT:-443}` ao entrypoint (que calcula sufixo vazio para 443 e `:porta` para o resto) e renderiza `return 301 https://$host${PORTA_HTTPS}$request_uri;`. `CORS_ORIGINS` passa a ser `${CORS_ORIGINS:-https://localhost}` (Origin sem porta em 443). Os testes reais cobrem Location default (`https://127.0.0.1/pagina`), Location customizado (`:9443`) e requisição TLS com HSTS. Os guards de `ci/test_dockerfile.py` e `ci/test_workflows.py` foram atualizados para o novo contrato.
O item 41 fecha o item 3 do endurecimento: eliminar anexos associados de PDF. A regressão foi escrita antes da correção e a classe `TesteAnexosDePdf` provou quatro falhas — a censura devolvia `/Names` e `/AF` intactos nas páginas alterada e preservada, a cópia sem censura mantinha os anexos, e a pós-verificação não rejeitava saída com anexo. A correção em `censura.py` adiciona `_remover_anexos`, que varre recursivamente a partir de `saida.Root` removendo `/AF` e referências a arquivos embutidos, e `_exigir_sem_anexo`, que reabre os bytes gravados e levanta `CensuraNaoVerificadaError` se sobrar qualquer anexo — `422` na censura e `400` no download sem censura (`limpar_pdf`), inclusive nesse caminho. Nada é rasterizado: o texto nativo das páginas segue preservado, porque quem lê o PDF pode precisar dele. Os quatro testes novos mais os dois de higiene passaram depois; os 197 testes da API e o gate completo ficaram verdes (`d29bf58`).
O item 42 corrige a causa do CI vermelho nos itens 1–3. Os sete testes de `TesteRequisicaoRealNoProxy` morriam com `IndexError` na leitura de `docker port` ou `Connection refused`, enquanto os outros 44 testes do bloco `ci.*` passavam; como `ci/verificar.py` roda esse bloco antes de `test_api`, os 197 testes da API nunca tinham chegado a rodar no CI desses commits. A causa raiz foi confirmada por experimento A/B em volume Docker: no Linux o `tempfile.mkdtemp` cria a pasta de certs em `0700` (no Windows ela aparece como `0777` sintético, por isso o gate local nunca falhava), e o `nginxinc/nginx-unprivileged` roda como uid 101 — incapaz de atravessar a pasta montada, o container saía com `[emerg] cannot load certificate ... Permission denied`. A regressão nova (`TestePermissaoDaPastaDeCerts`) falhou antes em dois pontos — a pasta ficava em `0o700` em vez de `0o755` no container Linux, e `_subir` ainda chamava `mkdtemp` direto — e passou depois com o helper `_diretorio_de_certs()`, que aplica `os.chmod(..., 0o755)`. O experimento A/B mostrou `Exited (1)` com `Permission denied` em `0700` e o proxy no ar em `0755`; a limpeza de containers, rede, volume e temporários do experimento foi confirmada. Commit `6a141a4`.
O item 43 fecha o item 4 do plano: orçamento agregado de rasterização. A regressão foi escrita antes da correção e provou três falhas — `ValueError not raised` no teste unitário (a soma passava do teto e o PDF seguia para o raster), `200 != 413` na rota de análise e o OCR de `censurar_pdf` rodando antes de qualquer checagem de orçamento. A correção cria `ocr.conferir_orcamento_rasterizacao`, que soma `pixels_rasterizados` de todas as páginas usando só geometria (nenhum `to_image`) e levanta `OrcamentoRasterExcedidoError` quando a soma passa de `MAX_PIXELS_DOCUMENTO` (padrão `400 000 000` pixels, ajustável por env); a chamada entra logo após o teto de páginas em `extrair_texto` e também dentro de `censurar_pdf`, e o teto individual por página continua sendo conferido primeiro para nomear a página culpada. Nas rotas `/api/analisar` e `/api/censurar` o erro vira `413` com a mensagem, em vez do `500` genérico. O dimensionamento do teto veio do benchmark em container com `--memory 2g` (o mesmo limite do compose de produção): baseline do processo com spaCy/Presidio em 187 MB, página de carta (8,4 Mpx) em 0,84–1,10 s e pior caso que passa no teto por página (~12 Mpx) em 1,35–1,45 s, ou ~9 Mpx/s — 400 Mpx gastam ~45 s dos 60 s de `TEMPO_TOTAL_OCR`, com margem para a detecção, e o pior caso anterior (50 páginas × 12 Mpx = 600 Mpx) passa a ser rejeitado de imediato, sem gastar slot nem CPU. O benchmark também expôs que o `pypdfium2` (5.15.2) não é thread-safe: duas threads chamando `pagina.to_image()` ao mesmo tempo derrubaram o processo com `double free or corruption`/segfault em `get_page` já na primeira rodada, e `OCR_CONCORRENCIA=2` no compose permite exatamente isso em produção — a janela é estreita, mas o resultado é corrupção de memória do processo inteiro. A correção cria `ocr.rasterizar_pagina`, que segura `_trava_rasterizacao` ao redor da única chamada ao pdfium (toda a biblioteca é usada dentro de `to_image`, de `PdfDocument` a `close`), usada por `extrair_texto` e `censurar_pdf`; o OCR (subprocesso do Tesseract) e a detecção seguem em paralelo, e com a trava as 10 rodadas concorrentes terminaram sem segfault. O pico medido com duas páginas de 12 Mpx em paralelo foi de 327 MB, 6× abaixo dos 2 GB, confirmando `OCR_CONCORRENCIA=2` sem alterar compose. Os cinco testes novos passaram depois (orçamento unitário antes do raster, `413` na API, orçamento na censura, asserção de que `to_image` roda sob a trava e smoke com quatro fios); gate completo verde, os três composes validados e `git diff --check` limpo. Push em `076bd17`.
O item 44 verifica C3 (manter verificação por página) sem alteração de código: o critério de aceite é a manutenção das duas classes de teste já entregues, e as seis verificações passaram verdes em execução isolada e no gate — ocorrência no texto extraído sem caixa na página copiada falha fechada, mais ocorrências do que caixas falha nomeando a página, página escaneada sem caixa só é copiada com prova de OCR (e falha com OCR cego ou sem palavras), e o orçamento do item 4 também barre `censurar_pdf` antes do raster. O status do plano passou de "parcialmente atendido" para concluído em C3, com as duas classes citadas como evidência.
O item 45 fecha C4 (política de ambiguidade) sem alteração de código: a evidência pedida era matriz de decisão aprovada mais teste de falha fechada. A matriz entrou como nova seção 6 do `PLANO_DPO.md` (o controle de alterações virou a seção 7, sem referências internas quebradas) e cobre onze situações ambíguas: confirmação exige as duas camadas — regex e Presidio — para virar item confirmado pré-marcado; CPF com dígito verificador inválido, NER local e sugestão da IA vão só para `revisar` com `selecionar_por_padrao: false`, e a IA com `origem: "contexto"` nunca vem marcada; e-mail com `@` perdido ou partido entra em `itens` sinalizado com `revisar: true`; item detectado sem caixa vira revisão no cliente; e ocorrência sem caixa correspondente, mais ocorrências do que caixas e página escaneada sem nenhuma caixa bloqueiam a saída com `422` em vez de copiar com o dado intacto — só página sem alvo confirmado é copiada sem redação. A rodada de evidência com 26 testes de `TesteCpfInvalidoParaRevisao`, `TesteCampoDeRevisao`, `TestEmailQuebrado`, `TesteVerificacaoDePaginaEscaneada`, `TesteOcorrenciasPorPagina` e `TesteAnalise.test_sugestao_da_ia_nao_vem_marcada` passou toda (`OK`), e o status do plano marcou C4 como concluído.

O item 46 corrige a censura de formulário: o rótulo ficava marcado e o dado passava, porque a sugestão de contexto tratava o nome do campo como valor e o detector não conhecia pares rótulo/valor. A regressão veio antes da correção — `TesteCamposDeFormulario` e `TesteRotuloDeSugestaoIa` falharam primeiro e depois ficaram verdes. O novo `campos.py` percorre as linhas, reconhece o maior rótulo conhecido apenas quando há separador explícito (`:`, `-`, `=`, `–`/`—`) e entrega o valor validado por tipo com início e fim exatos: nome, idade, CPF, RG, data de nascimento, sexo, signo, nome da mãe, nome do pai, e-mail, senha, CEP, endereço (decomposto em logradouro, número e bairro), cidade, estado, telefone fixo, celular, altura, peso, tipo sanguíneo e cor. Rótulo sozinho não vira item; altura, peso e idade entregam só o número; sexo e cor aceitam apenas valores de categoria; nome e demais rótulos ambíguos exigem separador, para não capturar o começo de uma frase. A mesma regra de rótulo foi aplicada à sugestão da IA (`_sem_rotulo`), que também ganhou a instrução de devolver só o valor. O layout do OCR passou a reconstruir palavras e linhas com coordenadas, sem duplicar o utilitário na censura. O gate completo ficou verde com recall ≥99% e FP ≤2; a suíte da API fechou em 219 testes (`e721a77`).

O item 47 fecha C5 (pós-processamento controlado) como item de evidência, no mesmo padrão de C3/C4: o comportamento já era limitado, então a entrega foi documentar e travar cada regra. A nova seção 8 do `PLANO_DPO.md` lista as oito correções que podem mudar o texto do OCR antes da detecção — arroba perdida, quebra física do e-mail, e-mail sem `@` legível, separadores de documento, ruído de CNPJ, CPF reprovado no dígito, múltiplas leituras de PSM e corte de coluna/tabela — com o que cada uma pode alterar, o que nunca faz, onde está e qual teste a prova. A classe `TestePosProcessamentoControlado` cobre os sete primeiros casos, mais o da mesclagem de candidatos: o reparo de arroba troca só o artefato e preserva local/domínio; e-mail truncado não é completado; a quebra física apenas reúne os pedaços; `normalizar_digitos` só remove separadores; o mapa de CNPJ converge apenas as letras documentadas e ainda exige dígitos verificadores, letra fora do mapa não é adivinhada; CPF inválido não é corrigido e vai para `revisar`; e a mesclagem de leituras não inventa palavra. Os 7 testes passaram de primeira e o comportamento segue sem mudança de código de produção.

O item 48 fecha C8 (arquivos de texto) pela segunda opção que o próprio plano admitia: recusa explícita em vez de censura real no `.txt`. A regressão foi escrita antes e falhou com `400 != 415`; a correção entrou antes da checagem de extensão da censura e devolve `415` com mensagem clara para `.txt`, `.csv`, `.json`, `.log` e `.py` — "a censura real só é gerada para PDF e imagem" — sem ecoar o dado no corpo. O original nunca volta como se fosse censurado, que é o que C8 proíbe. A análise de texto pelo `/api/analisar` continua funcionando, com teste próprio, porque a recusa vale só para a geração do arquivo censurado. A matriz de ambiguidade ganhou a linha correspondente e o status do plano marcou C8 como concluído.

O item 49 completa a separação entre rótulo e valor pela forma do campo, não por uma lista de rótulos. A regressão veio antes: `Peso: 20kg` virava item `Peso`/`20`, `Altura: 1,82m` virava `Altura`/`1,82`, e o NER devolvia `LOCALIZACAO: "Peso"`, `LOCALIZACAO: "Altura"` e `NOME_PESSOA: "Maria...\nCPF"` para `revisar`; no cliente, `buscar` casava `PE` dentro de `peso` por substring. A correção tem quatro partes. Primeiro, `campos.separar_rotulo` e `e_rotulo_sozinho` reconhecem a forma `rótulo + separador + valor` (`:`, `=`, `–`/`—`, ` - `) e cortam o rótulo; o item passa a carregar `rotulo` separado de `dado` no JSON, e nome com uma palavra (`Nome: Joao`) passa a ser confirmado porque o separador já delimita o valor. Segundo, `presidio_detector._limpar_entidade_local` corta o trecho na primeira linha, remove o rótulo, descarta o que sobrar com menos de 3 letras e ignora rótulos já tratados por `campos.py`. Terceiro, `ia_contexto._sem_rotulo` usa a mesma regra genérica, então `Matrícula: 998877` entrega `998877` mesmo sem o rótulo estar em lista alguma. Quarto, `detection.ts` ganhou `bordaDeValor`: valores com letras exigem fronteira de palavra (e siglas de 1–2 letras só casam na forma exata), enquanto números aceitam unidade colada (`20kg`) mas não outro dígito (`2024`). Os 15 testes de `TesteCampoDeRevisao`/`TesteRotuloDeSugestaoIa` passaram, a suíte da API fechou em 233 testes, o gate manteve `recall=99%`/`FP=2` e o web passou em typecheck, lint e build.

O item 50 remove o resto da censura que ainda morava no cliente. O `/api/censurar` já era quem aplicava a tarja desde `d9e2f27`, então `gerarPdfCensurado`, `gerarImagemCensurada`, `aplicarTarjas` e o helper `extensaoImagem` ficaram sem chamador: eram código morto que ainda baixava `pdf-lib` para o bundle. A limpeza apaga essas funções de `document.ts`, retira a dependência `pdf-lib` de `web/package.json`/`package-lock.json` e atualiza README, `web/README.md`, `PLANO_DPO.md` e este estudo para a regra atual: o navegador só renderiza a prévia com `pdf.js` e mostra o arquivo devolvido pela API. A detecção local e o desenho manual de áreas continuam, porque são funcionalidades de prévia e de escolha do cliente, não censura no front. O web passou em build, lint e typecheck; o gate completo manteve `recall=99%`/`FP=2`.

O item 51 limpa o código que sobrou sem uso depois dessas mudanças. No backend, saem `conhecimento_lgpd.nota` e a seção `notas` de `knowledge/lgpd.json` (nenhum consumidor lia), o wrapper `ocr_leu` de `eval/baseline.py` (o baseline usa `ocr_leu_normalizado`) e imports órfãos em `ci/test_nginx.py` e `eval/verificar_modelo.py`. No front, saem os assets nunca referenciados (`react.svg`, `vite.svg`, `hero.png`, `icons.svg`, `favicon.svg`) e o `export` de tipos/funções usados só dentro do próprio arquivo. Nada de fluxo foi removido: detecção local, desenho manual e scripts de avaliação continuam. A suíte da API fechou em 234 testes, o baseline em `99%`/`2 FP`, os testes do CI em 53 e o web em typecheck, lint e build.