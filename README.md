# PrivacyDocs — scanner de dados sensíveis

Monorepo com a API e a interface web do scanner.

- **API (FastAPI):** recebe PDF, imagem ou texto e detecta dados sensíveis; `POST /api/censurar` aplica a redação de fato no servidor (tarja preta em imagens/PDFs, texto removido).
- **Front (React):** mostra a prévia, separa o que regex/Presidio decidiu das sugestões da IA (sempre desmarcadas) e envia a escolha para a API, que aplica a redação; o navegador só renderiza com `pdf.js`.
- **Runtime determinístico por padrão:** regex + Presidio + Tesseract. A IA de contexto é opt-in (`IA_CONTEXTO=1`), nunca cria ou corrige dados, e as referências LGPD são anexadas pela API.
- **Hotfixes de estabilização (branch `hotfix/scanner-estabilizacao`):** OCR em scan com texto nativo, CNPJ alfanumérico, contexto de cartão por palavra inteira, decodificador único UTF-8/cp1252, tetos de itens/dados e MIME por extensão, bloqueio 413 no proxy e na API (inclusive corpo chunked sem `Content-Length`), `Content-Disposition` higienizado, mascaramento de dados confirmados antes de enviar ao provedor de IA, e OCR com timeout, teto de páginas/pixels e metade das chamadas ao Tesseract.

A API não devolve o documento: responde com os trechos detectados, classificação, risco, sinalização de revisão e — para imagens/PDFs digitalizados — as posições das palavras para o navegador destacar os itens na prévia; a redação é aplicada pela API.

Além de CPF, CNPJ, RG, cartão, e-mail, telefone, data de nascimento, ofício, agência, conta e PIX, o backend confirma **CEP, CNH, título e PIS/NIS** quando regex e Presidio concordam. CEP sem hífen e os demais documentos exigem rótulo explícito: números de protocolo ou tabela não viram documento só por terem 8 a 12 dígitos. Se um desses valores for igual a um CPF confirmado, o CPF prevalece na classificação.

`POST /api/analisar` também devolve `revisar`: pessoa (`NOME_PESSOA`), local (`LOCALIZACAO`) e CPF inválido **com rótulo** (ex.: `CPF: 123.456.789-00`), fora de `itens`. São sugestões com `revisar: true` e `selecionar_por_padrao: false`: não entram no baseline de recall/FP, não são pré-marcadas e não revelam modelo, fornecedor nem chave. Um número sem rótulo não vira "CPF inválido" — o corpus tem 59 números de protocolo que passariam no validador. Quem decide a censura continua sendo o cliente.

> **Uso empresarial / DPO:** o documento [`PLANO_DPO.md`](PLANO_DPO.md) registra o plano de isolamento, consistência para PDFs escaneados, auditoria/retensão/apagamento, corpus representativo e marcos de aprovação. Ele é um planejamento, não um atestado de conformidade.

## Estrutura

```text
.
├── api.py, detector.py, ocr.py, ocr_posicoes.py,
│   presidio_detector.py, regex_parser.py       # API e pipeline de detecção
├── test_api.py                                 # testes da API e do detector
├── Dockerfile                                  # imagem da API (Tesseract + pt)
├── requirements.lock.txt                       # dependências com hash SHA-256
├── web/                                        # front React/TypeScript (sem JSX)
│   ├── src/App.ts                              # fluxo envio → revisão → download
│   ├── src/components/redactor/                # cabeçalho, upload, prévia, achados, resultado
│   ├── src/lib/redactor/                       # contrato, API, detecção e prévia com pdf.js
│   ├── Dockerfile                              # dev (Vite)
│   └── Dockerfile.prod                         # produção (Nginx não privilegiado)
├── ci/                                         # gate, testes do gate e dos workflows
├── eval/                                       # baseline e corpus do cliente (não versionado)
├── .github/workflows/
│   ├── ci.yml                                  # testes, front, baseline e Trivy
│   ├── gitleaks.yml                            # varredura de segredos no histórico
│   ├── codeql.yml                              # análise estática (Python e JS/TS)
│   └── release.yml                             # imagens, SBOM, cosign e digests
└── docker-compose*.yml                         # dev, produção e deploy por digest
```

O antigo repositório `22felipefdev/redator-web` permanece apenas como histórico. A fonte canônica do front é `web/` neste repositório. O visual foi portado do protótipo `redesign-de-app-redator`, mas a implementação usa Vite/React com `React.createElement` em arquivos `.ts` (sem JSX), Tailwind 4 via PostCSS e fontes IBM Plex. A prévia é renderizada no navegador (`pdf.js`); a redação é aplicada pela API (`/api/censurar`), e o front só mostra o arquivo devolvido. Imagens usam OCR com coordenadas quando `posicoes` está presente, e arquivos de texto voltam intactos — só são sinalizados. Nenhum nome de fornecedor ou modelo aparece na interface.

## Executando

### Docker (recomendado)

```bash
docker compose up -d --build
```

| Serviço | Endereço | Observação |
| --- | --- | --- |
| API | http://localhost:8000 | `/api/saude` público; `/api/analisar` e `/api/censurar` exigem `Authorization: Bearer` |
| Front | http://localhost:5173 | proxy `/api` → `http://api:8000`, com token injetado no servidor |

Produção, sem recarga de código e com rootfs somente leitura:

```bash
API_AUTH_TOKEN="token-fornecido-fora-do-repo" \
TLS_CERT_DIR=/caminho/para/certificados docker compose -f docker-compose.prod.yml up -d --build
```

Por padrão a produção publica HTTP em `80` e TLS em `443` (`HTTP_PORT` e `WEB_PORT` sobrescrevem). O diretório informado em `TLS_CERT_DIR` precisa conter `fullchain.pem` e `privkey.pem` legíveis pelo usuário `101` do container; nenhum certificado entra no repositório. `API_AUTH_TOKEN` é a credencial interna: o Vite a injeta no proxy de desenvolvimento e o Nginx a renderiza no container de produção. Ela nunca entra no bundle do navegador, e a API falha fechado se nenhum token estiver configurado. O Nginx redireciona `HTTP_PORT` para HTTPS em `WEB_PORT` (o entrypoint injeta a porta publicada no `Location` do `301`, com sufixo vazio em 443), aplica TLS 1.2/1.3, HSTS, limite de corpo, rate limit e headers de segurança. Ao mudar `WEB_PORT`, ajuste também `CORS_ORIGINS` para a origem exata que o navegador enviar. A API **não publica porta no host**: só o Nginx a alcança na rede interna do Compose, e o compose de release não reintroduz essa publicação.

Deploy por digest (os valores vêm dos artefatos `evidencias-api` e `evidencias-web` do Release):

```bash
IMAGEM_API=ghcr.io/22felipefdev/redator-de-dados-sensiveis/api:v1.0.0@sha256:... \
IMAGEM_WEB=ghcr.io/22felipefdev/redator-de-dados-sensiveis/web:v1.0.0@sha256:... \
  docker compose -f docker-compose.prod.yml -f docker-compose.release.yml up -d
```

### Sem Docker

API (Python 3.13):

```bash
python -m venv .venv
.\.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock.txt
uvicorn api:app --host 0.0.0.0 --port 8000
```

Front (Node 22+):

```bash
npm ci --prefix web
API_URL=http://localhost:8000 npm run dev --prefix web
```

`API_URL` é necessário fora do Compose: por padrão o Vite usa `http://api:8000`, nome que só existe na rede do Docker. Em produção real, defina `CORS_ORIGINS` com o domínio HTTPS do front.

Para OCR local no Windows, instale o Tesseract com o idioma português (`por`) e, se o executável não estiver no `PATH`, defina `TESSERACT_CMD`. No Linux, `apt-get install tesseract-ocr tesseract-ocr-por` é suficiente.

### Sugestões contextuais da IA (laboratório)

Desligadas por padrão para manter o gate determinístico. Para testar no front:

1. Coloque a chave do provedor no `.env` da raiz (ignorado pelo Git): `IA_API_KEY=...` ou, se continuar no OpenRouter, `OPENROUTER_API_KEY=...`.
2. Acrescente `IA_CONTEXTO=1` nesse mesmo `.env`.
3. Rode `docker compose up --build` e abra `http://localhost:5173`.

Sem Docker, defina as duas variáveis no terminal antes do `uvicorn`. As sugestões aparecem com o selo **IA** e **checklist desmarcado**; CPF/RG/cartão/e-mail/ofício continuam sendo decididos por regex/Presidio. O contrato expõe `origem: "contexto"` — nunca o fornecedor ou o modelo.

A chamada ao modelo tem limite duro de **60 s** (`IA_TEMPO_TOTAL`): se o provedor demorar mais, a API devolve `itens` sem sugestões contextuais em vez de prender a resposta. A resposta que chegar depois fica em cache por conteúdo: reenviar o mesmo documento não gasta cota nem repete a espera. O front mostra um aviso próprio após 12 s e aborta em 90 s.

**Privacidade da IA contextual:** antes de enviar ao provedor, a API cobre com `█` todos os trechos já decididos por regex/Presidio (incluindo repetições e formas escritas de CNPJ), preservando índices e quebras de linha. O modelo nunca recebe CPF, CNPJ, RG, cartão, e-mail nem número de ofício confirmados — recebe apenas o resto do texto com essas áreas mascaradas, e sugestões sobreposta a uma área confirmada são descartadas pelo servidor. Só o que sobrar depois da máscara pode sair para o provedor; a escolha final continua sendo do cliente (`selecionar_por_padrao: false` e `revisar: true`).

O adaptador aceita qualquer endpoint compatível com OpenAI. O padrão continua sendo o OpenRouter; se a cota diária acabar (HTTP 429), o log avisa e, sem créditos, ela reinicia às **21:00 (Brasília)**. Criar outra chave ou conta não aumenta o limite: o OpenRouter governa a cota globalmente.

Opções para testar sem depender dessa cota:

| Serviço | `IA_BASE_URL` | `IA_MODELO` sugerido | Condição real |
| --- | --- | --- | --- |
| Google AI Studio | `https://generativelanguage.googleapis.com/v1beta/openai/` | `gemini-3.5-flash-lite` | Free tier de verdade; limites por projeto e RPD resetado à meia-noite (Pacific). **No free tier o Google usa os prompts para melhorar produtos** — use só atestado sintético. |
| Cerebras | `https://api.cerebras.ai/v1` | `qwen-3.8-27b` | US$ 5 de crédito de teste por 30 dias com método de pagamento verificado; não é gratuito permanente. ~300 RPM no trial. |
| Groq | `https://api.groq.com/openai/v1` | `openai/gpt-oss-20b` | Plano gratuito com limites menores; confira em `console.groq.com/settings/limits`. A tabela pública de limites é do plano Developer. |
| OpenRouter | padrão | `nvidia/nemotron-3.5-super-vl:free` | 50 requisições/dia sem créditos; lento em atestados longos. |

GitHub Models foi descontinuado em 30/07/2026 — não usar.

Para trocar de provedor, edite o `.env` (o Compose já repassa as variáveis):

```dotenv
IA_CONTEXTO=1
IA_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
IA_MODELO=gemini-3.5-flash-lite
IA_API_KEY=...
```

`IA_API_KEY` é a chave do provedor escolhido; `OPENROUTER_API_KEY` continua valendo como fallback. A chave do Gemini vem de `aistudio.google.com/apikey` e começa com `AIza` (ou `AQ` em chaves recentes) — a chave do OpenRouter **não** serve para ele (o script avisa se os prefixos não combinarem). Com o Gemini, o adaptador usa function calling em vez de `json_object`. Nenhum nome de fornecedor/modelo aparece na resposta da API.

Para checar modelo sem queimar cota:

```bash
python eval/verificar_modelo.py                                      # 0 requisições de inferência
python eval/verificar_modelo.py --base-url https://api.cerebras.ai/v1 --modelo qwen-3.8-27b
python eval/verificar_modelo.py --base-url https://api.groq.com/openai/v1 --modelo openai/gpt-oss-20b --ping   # 1 requisição mínima
python eval/verificar_modelo.py --base-url https://generativelanguage.googleapis.com/v1beta/openai/ --modelo gemini-3.5-flash-lite --real   # 1 atestado sintético
```

No OpenRouter o script mostra `is_free_tier`, `creditos restantes` e `free_model_daily_requests`; nos demais, consulta `/models`, se disponível. **Nunca rode `--real` com documento real**: o modo usa o atestado sintético embutido no script.

### Corpus e referência de LGPD

Dois corpus separados, com papéis diferentes:

- `knowledge/lgpd.json` — recortes oficiais da Lei nº 13.709/2018 e mapeamento `categoria → artigo`. É versionado, não contém PII e alimenta o campo `referencias_lgpd` da resposta. A referência é anexada por `conhecimento_lgpd.py` **depois** da IA, de forma determinística: o modelo nunca cria artigo nem explicação jurídica. Trechos que não estão literalmente na lei (ex.: planejamento familiar) vêm marcados como `"tipo": "interpretacao"`.
- `eval/corpus/contextos.jsonl` — documentos **falsos** com o esperado por caso. Não é versionado. Os índices são calculados, nunca digitados à mão.

```bash
python eval/avaliar_contexto.py --modo mock   # sem rede: testa validação e métricas
python eval/avaliar_contexto.py --modo live   # chama o modelo; números variam
python eval/avaliar_contexto.py --modo live --exigir   # falha se recall < 100 ou FP > 0
```

O modo `live` **não** entra no gate do CI, que precisa continuar determinístico.

## Contrato da API

| Rota | Uso |
| --- | --- |
| `GET /api/saude` | verificação de vida (`{"status":"ok"}`) |
| `POST /api/analisar` | upload multipart em `arquivo`; resposta `AnaliseResponse` (detecção) |
| `POST /api/censurar` | upload multipart + `itens` + `perfil` + `niveis`; aplica a redação real e irreversível no servidor e devolve `X-Correlation-Id` |
| `GET /api/auditoria?limite=100` | consulta da trilha somente com token do perfil `auditar`; devolve `eventos`, `integro`, `total` e `primeiro_seq`. **Não é alcançável pelo proxy público**: o Nginx responde `404` nessa rota, então a consulta usa a API pela rede interna |

Limites de `POST /api/censurar` (configuráveis por ambiente):
- `MAX_ITENS_CENSURA` — máximo de itens por requisição (padrão: `500`).
- `MAX_TAMANHO_DADO` — máximo de caracteres por `dado` (padrão: `200`).
- `TAMANHO_MAXIMO` — tamanho do corpo enviado (padrão: `20 MiB`); rejeitado com `413` antes do parsing, tanto no Nginx do front quanto no middleware da API. Quando não há `Content-Length` (chunked), a API conta os bytes à medida que chegam e devolve `413` assim que o teto é passado.

Toda resposta de `/api/censurar` — inclusive erros de autenticação ou validação — traz `X-Correlation-Id` com 32 dígitos hexadecimais gerados pelo servidor. O mesmo valor aparece no evento de auditoria, ligando o arquivo devolvido à decisão sem expor dado sensível:

```http
HTTP/1.1 200 OK
X-Correlation-Id: 9f2c4a7e6d1b4830a5c7e2f4b8d60193
Content-Disposition: attachment; filename="contrato_censurado.pdf"
Content-Type: application/pdf
```

```json
{"versao":1,"timestamp":"2026-11-30T15:00:00.000Z","id_correlacao":"9f2c4a7e6d1b4830a5c7e2f4b8d60193","operacao":"censurar","perfil":"auditoria","itens_solicitados":1,"itens_censurados":1,"modos":{"mascarar":1},"decisao":"censurado","status":200}
```

`/api/analisar` e `/api/saude` não recebem esse cabeçalho.

A trilha consultável fica em memória, com sequência monotônica e cadeia SHA-256 (`seq`, `hash`, `hash_anterior`); `integro` indica se o segmento retido foi alterado. O teto é `AUDIT_MAX_EVENTOS` (padrão: `1000`) e `limite` vai de `1` a `1000` (padrão: `100`). A consulta **não** gera evento próprio. Isso é detecção de alteração, não imutabilidade: o histórico durável continua sendo o log coletado externamente, e storage WORM/SIEM depende de decisão de infraestrutura registrada no [`PLANO_DPO.md`](PLANO_DPO.md).

```json
{
  "arquivo": "contrato.pdf",
  "posicoes": {
    "largura": 1240,
    "altura": 1754,
    "palavras": [{"texto": "CPF:", "x": 72, "y": 180, "largura": 30, "altura": 12}]
  },
  "itens": [
    {"dado": "123.456.789-09", "tipo": "CPF", "risco": "high", "revisar": false, "original": null}
  ]
}
```

`posicoes` existe quando há OCR com coordenadas. Texto puro apenas sinaliza os itens; a redação de PDFs e imagens é feita pela API. O contrato é fixado por `response_model` (Pydantic usado apenas nos modelos de resposta do FastAPI).

## Verificação

```bash
python ci/verificar.py
python ci/verificar.py --exigir-baseline   # quando eval/corpus estiver disponível
```

O gate verifica: sintaxe, testes do gate/lock/workflows, testes da API, `npm run build` e `npm run lint` em `web/`, recall **≥ 99%**, no máximo **2** falsos positivos e auditoria de dependências/imagem. Use `--container redator-api-1` quando o Python local não tiver FastAPI. O corpus do cliente não é versionado; sem ele o baseline é avisado e ignorado, a menos que `--exigir-baseline` seja usado.

### Limites de OCR e texto

Todo PDF é tratado como imagem de página: cada página é rasterizada e lida pelo OCR, mesmo quando há texto nativo. `PDF_TEXTO_NATIVO` (padrão: `0`) é a regra explícita que permite incluir esse texto nativo como complemento na extração e como caixa/evidência na censura; com `1`, o nativo volta a ser mesclado ao OCR. Sem o opt-in, uma página que não pode ser provada pelo OCR falha fechada.

O OCR do Tesseract é protegido contra documentos grandes ou travados:

- `config/ocr.json` é o **arquivo de configuração versionado** do OCR (C2): idioma (`por`), DPI alvo (`300`), timeout por página (`60` s), OEM/PSM e todo o pré-processamento (escala, contraste, nitidez e borda). `ocr.py` é a fonte única desses valores; `ocr_posicoes.py` e `censura.py` importam de lá, e `ocr.configuracao_tesseract(psm)` monta as flags. Mudar um parâmetro é mudar o arquivo, com diff revisável — e o mesmo PDF escaneado gera a mesma saída em execuções repetidas no mesmo ambiente.
- `TESSERACT_TIMEOUT` (padrão: `30` s) — prazo duro para **cada** chamada ao Tesseract; vale para extração, posições e censura. `OCR_TIMEOUT` (padrão: `60` s) continua como teto por chamada no OCR de imagens, sempre limitado pelo tempo restante.
- `TEMPO_TOTAL_OCR` (padrão: `60` s) — prazo total da requisição, contado desde o início (inclusive a espera no semáforo) e compartilhado por todas as chamadas. Esgotado, a API devolve `408` antes do abort de `90` s do navegador; um scan longo não fica preso segurando um slot.
- `MAX_PAGINAS_OCR` (padrão: `50`) — PDFs com mais páginas são rejeitados antes do OCR.
- `MAX_PIXELS_PAGINA` (padrão: `12 000 000` pixels) — conta os **pixels rasterizados** a 300 DPI, não as dimensões em pontos. Uma página de 3464×3464 pt (12 Mpt²) vira ~208 Mpx e é rejeitada antes do raster; um A4 tem ~8,7 Mpx.
- `MAX_PIXELS_DOCUMENTO` (padrão: `400 000 000` pixels) — orçamento **agregado** do documento: a soma dos pixels rasterizados de todas as páginas. Cada página pode passar no teto individual e o PDF ainda assim pedir centenas de Mpx no total; a soma é conferida com geometria sola, antes do primeiro raster e do primeiro OCR, e o arquivo recebe `413` nas rotas de análise e de censura. O teto veio do benchmark de RAM/tempo: raster+OCR rende ~9 Mpx/s, então 400 Mpx gastam ~45 s dos 60 s de `TEMPO_TOTAL_OCR`, com margem para a detecção — e o pior caso antes deste teto (50 páginas × 12 Mpx = 600 Mpx) é rejeitado de imediato.
- A rasterização do pdfium (`pypdfium2`) passa por uma trava global (`ocr.rasterizar_pagina`): a biblioteca não é thread-safe e, com `OCR_CONCORRENCIA=2`, duas requisições rasterizando ao mesmo tempo corrompiam a memória do processo (segfault reproduzido no benchmark). A trava cobre só a chamada ao pdfium; o OCR (subprocesso do Tesseract) e a detecção seguem em paralelo, e o pico medido com duas páginas de 12 Mpx em paralelo foi de 327 MB no limite de 2 GB do compose de produção.
- O texto é derivado do `image_to_data` (2 chamadas por imagem em vez de 4), cortando pela metade as execuções do Tesseract.
- Na censura de PDF, toda página copiada sem caixa também é verificada por OCR (e pelo texto nativo somente quando `PDF_TEXTO_NATIVO=1`). Se uma página com imagem não produzir nenhuma palavra e não estiver em branco, a censura falha com `422` em vez de devolver o arquivo — não existe verificação silenciosa de scan.
- A verificação é por página de saída, não por documento: se o texto extraído, o nativo (quando habilitado) ou o OCR mostrarem mais ocorrências de um item selecionado do que caixas encontradas, a censura falha com `422` em vez de copiar a página. Um trecho partido em duas linhas exige uma caixa por segmento, e a mensagem identifica a página.
- `MAX_CARACTERES_TEXTO` (padrão: `900 000`) — teto aplicado ao texto extraído antes do Presidio/spaCy, inclusive em PDFs e imagens. Um `.txt`/`.csv`/`.log` maior recebe `413` com o motivo; o limite fica abaixo do `nlp.max_length` padrão do spaCy (`1 000 000`), que causaria `500`.
- `IA_MAX_CARACTERES` (padrão: `20 000`) — só esse prefixo do texto, já com os dados confirmados mascarados, é enviado ao provedor quando a IA está ligada. O restante fica na API, limitando custo e volume de dado pessoal fora da infraestrutura.

## Segurança e supply chain

- `requirements.lock.txt` registra todas as dependências, incluindo o modelo spaCy, com hash SHA-256. O Dockerfile instala com `--require-hashes`.
- Imagens-base (Python, Node e Nginx) e Ações do GitHub fixadas por digest/SHA.
- `.github/workflows/ci.yml`: `pip-audit` no lock e Trivy na imagem. O Trivy ignora somente `pip/_vendor/vendor.txt` e `pip/_vendor/bom.cdx.json`, manifestos internos do pip que fixam versões vendidas diferentes das instaladas na aplicação.
- `.github/workflows/gitleaks.yml`: Gitleaks no histórico inteiro (push, PR e agenda semanal). O resultado sai no log e no resumo da execução; comentários de PR e artefatos ficam desligados porque o job só tem `contents:read`.
- `.github/workflows/codeql.yml`: CodeQL em Python e JavaScript/TypeScript com `build-mode: none` (linguagens interpretadas) e envio dos resultados ao Code Scanning (`security-events: write`).
- `.github/workflows/release.yml`: publica `ghcr.io/<owner>/<repo>/api:*` e `/web:*`, gera SBOM SPDX com Syft, assina e atesta com cosign keyless, verifica por digest e publica os digests como artefatos.
- A única PII em disco é o arquivo da própria requisição, em diretório `0700` com namespace por upload, apagado em sucesso/falha e limpo se o processo reiniciar. Não há cache entre requisições: OCR e sugestões contextuais são recalculados a cada upload, e respostas tardias da IA são descartadas.
- `/api/analisar` e `/api/censurar` exigem `Authorization: Bearer`; o token é configurado fora do repositório e injetado pelo proxy (Vite no dev, Nginx renderizado por `envsubst` na produção). Os perfis `analisar`, `censurar` e `auditar` são independentes (`AUTH_TOKEN_ANALISAR`, `AUTH_TOKEN_CENSURAR`, `AUTH_TOKEN_AUDITAR`); um token sem o perfil da rota recebe `403`. `/api/saude` continua público para o healthcheck. Sem token configurado, a API responde `503` em vez de liberar acesso.
- Cada chamada às rotas de documento emite um evento JSON no logger `privacydocs.auditoria` com timestamp, id de correlação opaco, unidade (`AUDIT_TENANT`), extensão, tamanho, páginas, contagens por tipo, decisão, duração e status. Nome de arquivo, valores detectados e texto nunca entram no evento; negativas de autenticação também são registradas. A trilha é log local — imutabilidade ainda depende de B6 no [`PLANO_DPO.md`](PLANO_DPO.md).
- Os temporários `req-*` são apagados ao fim de cada upload e, em background, a cada `LIMPEZA_INTERVALO_SEGUNDOS` (padrão `3600`), removendo resíduos mais velhos que `TEMP_TTL_SEGUNDOS` (padrão `86400`); o compose de produção fixa esses valores. Os logs de API e proxy são rotacionados em `10m` por arquivo, até `3` arquivos. Os prazos finais de retenção da trilha são proposta técnica no [`PLANO_DPO.md`](PLANO_DPO.md) e aguardam aprovação formal.
- `.env` e `.idea/` estão no `.gitignore` da raiz: o segundo evita que configurações locais da IDE entrem no repositório (antes só o `workspace.xml` era ignorado, dentro da própria pasta).
- `.gitattributes` marca `.env*`, `.idea/` e `eval/` com `export-ignore`: mesmo que algum desses arquivos entre no índice, `git archive --format=zip` não os inclui no pacote compartilhado.
- O `Content-Disposition` das respostas não usa o nome cru do cliente: caminhos, caracteres de controle, aspas e `;` são removidos, o nome é limitado e enviado como `filename=` ASCII mais `filename*=UTF-8''...` (RFC 5987).
- O Nginx redireciona HTTP para HTTPS no próprio container (portas internas `8080`/`8443`), usa TLS 1.2/1.3 com certificados montados de `TLS_CERT_DIR`, envia HSTS, não anuncia a versão (`server_tokens off`), envia CSP, `nosniff`, `X-Frame-Options`, `Referrer-Policy` e `Permissions-Policy` com `always`, e limita requisições por IP (`api`: 10 r/s, burst 20; estáticos: 30 r/s, burst 60; excesso retorna `429`).
- `GET /api/auditoria` **não passa pelo proxy público**: um `location = /api/auditoria` com `return 404` existe nos dois blocos de servidor (HTTP e HTTPS), antes de qualquer `proxy_pass`, então o token de serviço injetado nunca vira credencial de leitura da trilha. Quem consulta a trilha fala com a API pela rede interna, com o perfil `auditar`. O `404` esconde que a rota existe; as demais rotas seguem sendo roteadas normalmente. A cobertura está em `ci/test_nginx.py`, que sobe o Nginx de produção com um backend falso e faz requisição de verdade.

## Release

Ao publicar uma tag `v*`, o workflow gera as duas imagens a partir deste repositório. A release `v1.0.0` está publicada com assinatura, atestação SPDX e digests; a tag aponta para o commit do monorepo unificado.
