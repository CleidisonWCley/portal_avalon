# OCR Guild Rank Extractor — Portal Avalon V7.8.2

Subprojeto responsável por extrair, revisar e consolidar o ranking de Raid da Guilda Avalon a partir dos screenshots do jogo.

O fluxo preserva o método simples do projeto:

```text
atualizar NOMES_VALIDOS (quem está na guilda)
→ substituir img1 até img5 em assets/images/
→ informar número e data da raid
→ executar OCR
→ conferir CSV bruto e revisado
→ validar
→ promover para o Portal (tools/promover_raid.py)
```

## Documentação relacionada

- [`../../docs/REGRAS_E_DADOS.md`](../../docs/REGRAS_E_DADOS.md)
- [`../../docs/MANUTENCAO_E_DEPLOY.md`](../../docs/MANUTENCAO_E_DEPLOY.md)
- [`../../docs/TESTES.md`](../../docs/TESTES.md)

## Blindagem das correções

As correções manuais não são mais identificadas apenas por imagem e linha. Elas ficam dentro do número da raid:

```python
CORRECOES_LINHAS_POR_RAID = {
    133: {
        ("img1.jpeg", 3): {
            "nome": "Cley",
            "frequencia": "21/21",
            "dano": 6418524181,
        }
    }
}
```

Ao executar a Raid 134, somente o bloco `134` poderá ser carregado. Uma correção da Raid 133 nunca será aplicada silenciosamente na coleta seguinte.

O CSV bruto é salvo **antes** das correções. O CSV revisado e o JSON oficial são gerados depois.

Regras da correção de linha:

- use para **dano ou frequência** errados; para **nome** errado, prefira `NOMES_VALIDOS` e `ALIASES_MEMBROS`;
- o nome da imagem é tolerante: `("img1.jpeg", 3)` também vale para o print `Img1.jpg` (maiúsculas e extensão são ignoradas);
- o nome informado precisa existir em `NOMES_VALIDOS`;
- uma correção que não encontra nenhuma linha lida vira **erro** no relatório (antes passava em silêncio);
- duas correções para a mesma linha (ex.: `img1.jpeg` e `Img1.jpg`) são recusadas.

## Padrão das imagens

Use somente:

```text
assets/images/
├── img1.jpeg
├── img2.jpeg
├── img3.jpeg
├── img4.jpeg
└── img5.jpeg  # opcional, posições 29 e 30
```

Os prints ficam fora do Git (`assets/images/*` é ignorado, só o `.gitkeep` é versionado); o que fica versionado é a fixture em `tests/fixtures/raid_N/`. Maiúsculas e minúsculas no nome não importam (`Img1.jpg` vale). Para usar outra pasta: `--images-dir`.

Regras:

- extensões aceitas: `.jpeg`, `.jpg` e `.png`;
- imagens devem começar em `img1` e seguir sem lacunas;
- máximo de cinco imagens;
- nomes extras ou fora do padrão bloqueiam a execução;
- cada uma das quatro primeiras imagens processa até sete linhas;
- a quinta processa somente as duas vagas restantes da guilda.

## Instalação

Na raiz do subprojeto:

```bash
cd ocr/guild-rank-ocr
python -m venv .venv
```

Windows:

```powershell
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

Linux e macOS:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
```

O Tesseract também precisa estar instalado. O programa procura:

1. variável `TESSERACT_CMD`;
2. executável no `PATH`;
3. `C:\Program Files\Tesseract-OCR\tesseract.exe`.

## Executar uma nova raid

1. Em `src/config.py`, deixe `NOMES_VALIDOS` com exatamente quem está na guilda **nesta** raid (entrou: acrescente o nick; saiu: apague).
2. Coloque os prints em `assets/images/`.
3. Rode:

```bash
python -m src.main --raid 145 --ended-at 2026-12-02 --source official
```

Antes do OCR a lista é conferida (nome repetido, vírgula faltando, acima da capacidade da guilda).

### Proteção contra repetição

Se os arquivos da raid já existirem, a execução é bloqueada. Para reprocessar conscientemente:

```bash
python -m src.main --raid 133 --ended-at 2026-06-17 --source official --force
```

Nunca use `--force` sem antes conferir os arquivos existentes.

## Arquivos gerados

Para a Raid 133:

```text
output/
├── csv/
│   ├── raid_133_bruto.csv
│   └── raid_133_revisado.csv
└── json/
    ├── raid_133.json
    └── raid_133_relatorio.json
```

- **`raid_133_bruto.csv`:** resultado original do Tesseract para auditoria;
- **`raid_133_revisado.csv`:** dados conferidos e normalizados;
- **`raid_133.json`:** fonte validada usada na promoção;
- **`raid_133_relatorio.json`:** resumo de imagens, correções, pendências e promoção.

## Elenco: `NOMES_VALIDOS` é a fonte da verdade

Você escreve em `NOMES_VALIDOS` quem está na guilda na raid. O código **não adivinha** entradas nem saídas: ele conta a partir da lista, compara com a raid anterior (`output/json` e histórico publicado) e informa no terminal o que reconheceu:

| Categoria | Regra |
| --- | --- |
| permanecem | estavam na raid anterior e continuam em `NOMES_VALIDOS` |
| saíram | estavam na raid anterior e **não** estão mais em `NOMES_VALIDOS` (`[SAIU]`) |
| novos | estão em `NOMES_VALIDOS` e nunca apareceram em raid anterior (`[NOVO]`) |
| retornantes | estão em `NOMES_VALIDOS`, não estavam na raid anterior, mas já estiveram antes (`[RETORNOU]`) |
| ausentes | estão em `NOMES_VALIDOS` mas não aparecem no ranking: entram como 0/21 (`[AUSENTE]`) |

Exemplo do terminal (Raid 145):

```text
Elenco da Raid 145 (comparado com a Raid 144; fonte: NOMES_VALIDOS)
  no elenco 30 | permanecem 26 | saíram 2 | novos 4 | retornantes 0 | ausentes no ranking 0
  [SAIU]       MJ馬McQueen (última: Raid 144, 21/21)
  [SAIU]       DuckDolnad (última: Raid 144, 21/21)
  [NOVO]       Adotadoss (posição 6, 21/21, dano 7.380.068.074)
  ...
```

A automação só informa; as travas que **bloqueiam** a promoção são:

- nome no ranking que não está em `NOMES_VALIDOS` (membro novo esquecido ou nick lido errado): a linha fica pendente e o relatório mostra a leitura do OCR e o recorte em `output/revisao/raid_N/`;
- membro **novo** reconhecido só por semelhança (ex.: `Adotados` digitado errado em vez de `Adotadoss`): confira a grafia no jogo e corrija a lista;
- elenco acima da capacidade, repetido ou com nomes colados.

Quem está em `NOMES_VALIDOS` e some do ranking entra como ausente (0/21) e o terminal avisa; se ele saiu, apague-o da lista. Nick com caracteres que o Tesseract não lê (kana, kanji, ideogramas) precisa de um alias em `ALIASES_MEMBROS` (ex.: `爱ZERO` é lido como `ZERO`) ou de um modelo visual (`gerar_modelos_nomes`).

```bash
python -m src.main --raid 145 --ended-at 2026-12-02 --force   # reprocessa, depois de editar a lista
python -m src.utils.elenco --raid 143                          # audita uma raid já processada
```

## Alinhamento das linhas e leitura dos campos

No perfil tablet/desktop, cada linha é localizada pela **pílula escura de dano** (contraste local entre a pílula e o fundo do cartão), e não por uma grade fixa. O scroll da lista para em pontos diferentes em cada print, e uma grade fixa fazia os recortes pegarem pedaços de duas linhas. O cartão rosa fixo "minha posição" (última linha da tela) é ignorado. Se uma pílula não for detectada, a posição é estimada pelo passo (~115 px) e o console avisa.

- **Nome:** o recorte termina no badge roxo "Nv.", então o nível e o cargo ("Mestre da Guilda") não entram no OCR.
- **Dano:** a leitura só é confiável com o agrupamento de milhares íntegro (`7.695.963.918`). Um dígito a mais ou a menos é rejeitado e, sem leitura íntegra, vale a maioria entre as variantes. Se mesmo assim ficar incerto, a linha recebe `dano_suspeito`.
- **Ordem do ranking:** o dano nunca pode aumentar de uma posição para a próxima. Se aumentar, o relatório lista o erro e a raid fica em revisão pendente. Linhas repetidas entre prints (scroll que recua no fim) são ignoradas.

## Nomes que o Tesseract não lê

Nomes em japonês e com kanji (`ヴァルディネイ`, `カミナリ`, `MJ馬McQueen`) são reconhecidos **visualmente**, comparando o recorte com modelos em `assets/nomes/`. O modelo só vale com correlação alta e margem sobre o segundo colocado; na dúvida, o fluxo normal (OCR de texto e revisão) continua. Para cadastrar ou atualizar um modelo, inclua o nome em `MODELOS_NOMES` (`src/config.py`) e rode:

```bash
python -m src.gerar_modelos_nomes --imagem assets/images/img2.jpeg --linha 2 --nome ヴァルディネイ
python -m src.gerar_modelos_nomes --listar
```

Os modelos foram feitos para screenshots do mesmo aparelho/escala dos oficiais.

## Reconhecimento de nomes

A lista oficial é `NOMES_VALIDOS` (elenco da raid): aliases e fuzzy só valem para quem está nela.

Aliases de um ou dois caracteres, como `wa`, `cr`, `Zz` e `ee`, continuam úteis em correspondência exata, mas não participam do fuzzy matching. Isso evita que um ruído longo seja associado incorretamente a um nome curto.

Resultados ambíguos permanecem marcados para revisão.

## Desempenho

O OCR tenta primeiro a variante em escala de cinza. A variante OTSU é usada somente quando o primeiro resultado não é válido. Isso reduz chamadas desnecessárias ao Tesseract sem remover o fallback de qualidade.

## Promoção segura

Partindo da raiz do Portal, um único comando:

```bash
python tools/promover_raid.py --raid 145              # simula, mostra o resumo e pergunta
python tools/promover_raid.py --raid 145 --simular    # só simula: nada é gravado
```

Ele confere o relatório (validada, 0 pendências, ainda não promovida), simula em cópia temporária, valida, confirma que as bases anteriores usadas na média dos jogadores foram preservadas, pede confirmação, faz backup, promove, valida de novo e, se algo falhar depois de gravar, restaura o backup. Ao final:

```text
Raid promovida: 145 - Raid anterior: 144 - bases anteriores preservadas para a média: Raid 144, Raid 143, Raid 142
```

O histórico publicado guarda as 4 raids mais recentes; ao entrar a nova, só a mais antiga sai da janela (o JSON dela continua em `output/json`, que **não deve ser apagado**: alimenta a comparação de elenco). A lógica de rotação continua em `tools/promote_raid_history.py`.

## Validação

Após promover:

```bash
python tools/validate_raid_history.py \
  --history web/data/raids/raid_history.json \
  --current web/data/raids/raid_atual.json

python tools/run_tests.py --quick
```

(`promover_raid.py` já valida o resultado; o comando abaixo serve para conferência manual.)

Avisos sobre bases estimadas e frequências históricas baixas são esperados. Erros impedem o commit.

## Estrutura principal

```text
src/
├── main.py                 # CLI, imagens, saídas e relatório
├── config.py               # NOMES_VALIDOS (elenco), aliases, limites, coordenadas e correções por raid
├── ocr/extractor.py        # recortes, variantes e Tesseract
└── utils/
    ├── elenco.py           # compara NOMES_VALIDOS com o histórico (saiu/novo/retornou/ausente)
    ├── export.py           # CSV
    ├── name_matcher.py     # aliases e fuzzy protegido
    ├── postprocess.py      # normalização, resumo e validação
    ├── review.py           # correções vinculadas à raid
    └── text_cleaning.py    # limpeza dos campos
```

## Raid 133 processada

```text
Encerramento: 17/06/2026
Fonte: oficial
Participantes: 28
Ausentes: 0
Dano total: 116.390.205.306
Correções necessárias: 12
Status: validada e promovida
```
