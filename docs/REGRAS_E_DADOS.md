# Regras de negócio e dados

## 1. Fontes da verdade

| Informação | Arquivo |
|---|---|
| raid atual | `web/data/raids/raid_atual.json` |
| histórico e políticas | `web/data/raids/raid_history.json` |
| correções manuais comprovadas | `web/data/raids/raid_manual_overrides.json` |
| raid anterior compatível | `web/data/raids/raid_anterior.json` |
| caminhos consumidos pelo app | `web/assets/js/data.js` |
| membros, aliases e correções por raid | `ocr/guild-rank-ocr/src/config.py` |
| artefatos OCR identificados | `ocr/guild-rank-ocr/output/csv/raid_*` e `output/json/raid_*` |
| insígnias | `web/data/insignias.json` |
| ciclo dos guardiões | `web/data/guardians_registry.json` |
| galeria | `web/data/gallery/eventos.json` |
| modos e mapas da Liga | `web/data/arenas.json` |

Screenshots são evidência primária. O JSON tratado é derivado revisado. O histórico publicado é a fonte operacional do site. Não corrija somente um derivado sem registrar e conferir a origem.

## 2. Schema resumido das raids

### `raid_atual.json`

- `raid`: número, encerramento, origem e data de geração;
- `resumo`: totais, data, participantes, ausentes e dano da guilda;
- `membros`: nome, frequência, dano e status;
- `duplicados` e `raw_normalizado`: auditoria do OCR.

### `raid_history.json`

- `settings`: políticas, limites e tamanho da base;
- `seed`: origem da carga histórica;
- `raids`: raid atual e anteriores normalizadas.

### `raid_manual_overrides.json`

Usar somente para correções históricas comprovadas. Não utilizar para melhorar artificialmente resultados ou patentes.

## 3. Hall da Evolução

### Fórmula

```text
percentual = ((dano atual - média histórica válida) / média histórica válida) × 100
```

A raid atual nunca entra na própria média.

### Histórico válido

- frequência conhecida `>= 15/21`: entra na média;
- frequência conhecida `< 15/21`: é excluída;
- frequência desconhecida (`null`): entra como base estimada;
- dano vazio ou zero: não entra;
- são necessárias pelo menos duas raids válidas para percentual confiável.

## 3.1 Ciclo dos Guardiões

A V7.9.0 adicionou um cadastro interno para membros que ainda não devem aparecer publicamente no Hall. A V7.9.0.2 automatiza a tag temporária quando o próprio histórico mostra início de jornada ou retorno à batalha.

Estados operacionais:

| Estado | Exibição pública | Efeito nos cálculos |
|---|---|---|
| `aguardando_primeira_raid` | não aparece sem dano e frequência válidos | não entra em média, ranking ou evolução |
| primeira raid válida sem histórico suficiente | aparece como **Defensor em Início de Jornada** | não disputa ranking evolutivo sem base mínima |
| retorno à batalha sem base mínima | aparece como **Defensor Retornante** | nova base de evolução em formação |
| base comparativa mínima atingida | tag temporária some | volta às patentes normais do Hall |
| `fora_da_guilda` sem raid válida | não aparece no Hall atual | histórico antigo é preservado |

Regra central:

```text
sem dano válido + sem frequência válida + sem raid registrada = não renderizar no Hall
```

As tags `Defensor em Início de Jornada` e `Defensor Retornante` reutilizam a insígnia de **Defensor de Avalon**. Elas são reconhecimento narrativo temporário, não novas patentes competitivas, e podem ser inferidas sem cadastro manual quando houver raid válida e base comparativa insuficiente.

### Limite de melhor posição pela frequência atual

| Faixa | Frequência mínima |
|---|---:|
| Top 1–3 | `18/21` |
| Top 4–10 | `15/21` |
| Top 11–20 | `12/21` |
| Top 21–30 | `6/21` |
| Fora do Hall | abaixo de `6/21` |

A frequência define a melhor posição permitida; não garante uma colocação. Posições superiores podem permanecer vagas e não devem ser renumeradas artificialmente.

### Ordem dos candidatos

1. maior percentual de evolução;
2. maior frequência atual;
3. maior evolução absoluta;
4. maior dano atual;
5. nome em ordem alfabética.

### Patentes

As patentes pertencem à posição final do Hall, não ao jogador. Elas devem ser recalculadas a cada raid.

## 4. Ranking de dano

Somente membros com dano válido, ataques acima de zero e status não ausente recebem posição numérica.

Desempate:

1. dano atual decrescente;
2. frequência atual decrescente;
3. nome.

O ranking de dano é independente do Hall de evolução.

## 5. Ausentes e base insuficiente

Membros ausentes permanecem visíveis no Registro e na Busca com:

- dano zero ou traço;
- frequência `0/21`;
- ranking `Incalculável`;
- evolução `Incalculável`;
- Hall `Fora do Hall`.

Novo membro não recebe histórico inventado. Ele permanece sem base suficiente até acumular raids válidas.

## 6. Consulta histórica do Registro

A V7.8.3 usa as quatro entradas atuais do histórico somente para consulta visual:

| Exibição | Confiança |
|---|---|
| Raid 133 | oficial |
| Raid 132 | oficial |
| Raid 131 | estimada |
| Raid 130 | estimada |

As labels 130 e 131 são inferidas na interface pela sequência oficial, sem renomear ou regravar os JSONs históricos.

### Evolução individual

- a tendência recente prioriza Raid 132 contra Raid 133;
- Raids 130 e 131 servem como contexto histórico;
- frequência conhecida abaixo de `15/21` aparece, mas é marcada como fora da média;
- frequência desconhecida permanece estimada;
- ausência de registro não vira dano zero;
- somente a posição atual do Hall é exibida, pois não existem snapshots oficiais das posições anteriores.

### Evolução coletiva no Registro

A comparação coletiva existe somente em `web/pages/registro.html`; a página Raid não carrega o histórico da guilda.

- o gráfico permanece em ordem cronológica, Raid 130 até Raid 133;
- a tabela abre por padrão da Raid 133 até a 130;
- o usuário pode alternar a tabela para ordem crescente;
- dano total, participantes e média por membro são exibidos juntos;
- os filtros individuais não alteram os totais da guilda.

## 7. Histórico e rotação

`raid_history.json` respeita `settings.maxStoredRaids`. A promoção de uma nova raid:

- publica a nova atual;
- rebaixa a atual anterior;
- limita o histórico;
- filtra o histórico pelo elenco atual;
- preserva a versão do schema existente.

Políticas importantes:

- frequência desconhecida permanece `null`;
- frequência conhecida abaixo do limite não entra na média;
- saída de um membro não autoriza apagar evidência histórica arbitrariamente;
- aliases preservam o nick canônico.

## 8. Atualização de uma nova raid

### Preparação

1. confirmar que a raid terminou;
2. obter screenshots completos e sem linhas cortadas;
3. colocar `img1` até `img5`, sem lacunas, em `ocr/guild-rank-ocr/assets/images/`;
4. revisar entradas, saídas e mudanças de nick;
5. deixar `NOMES_VALIDOS` com exatamente quem está na guilda nesta raid (entrou: acrescente; saiu: apague) e `ALIASES_MEMBROS` quando necessário; o código compara a lista com a raid anterior e informa no terminal quem saiu, quem é novo e quem retornou;
6. informar número, data de encerramento e origem da coleta.

As quatro primeiras imagens aceitam até sete linhas. `img5` é opcional e processa somente as posições 29 e 30.

### OCR e revisão

```bash
cd ocr/guild-rank-ocr
python -m src.main --raid 134 --ended-at AAAA-MM-DD --source official
```

O pipeline gera:

```text
output/csv/raid_134_bruto.csv
output/csv/raid_134_revisado.csv
output/json/raid_134.json
output/json/raid_134_relatorio.json
```

Regras de blindagem:

- o CSV bruto é preservado antes de qualquer correção;
- correções são carregadas somente do bloco da raid informada;
- aliases de um ou dois caracteres não participam do fuzzy matching;
- arquivos existentes bloqueiam nova execução, salvo uso consciente de `--force`;
- nome do ranking que não está em `NOMES_VALIDOS`, membro novo reconhecido só por semelhança, duplicidades, frequência inválida e dano suspeito geram pendência;
- a lista `NOMES_VALIDOS` é conferida antes do OCR (nome repetido, vírgula faltando, acima da capacidade);
- a promoção exige `status: validada` e zero registros pendentes.

A Raid 133 usa 12 correções verificadas nos screenshots oficiais; as demais 16 linhas foram aceitas diretamente após normalização do OCR.

### Promoção

Na raiz do Portal:

```bash
python tools/promover_raid.py --raid 134
```

`promover_raid.py` simula a promoção numa cópia temporária, valida, confirma que as bases anteriores usadas na média foram preservadas e só então grava, com backup e restauração automática em caso de falha. A promoção bloqueia número ausente, raid repetida ou inferior, relatório inválido e pendências. Para ensaiar sem gravar: `--simular`.

### Validação

```bash
python tools/validate_raid_history.py \
  --history web/data/raids/raid_history.json \
  --current web/data/raids/raid_atual.json

python tools/run_tests.py --quick
```

Avisos de base estimada ou frequência histórica baixa podem ser esperados; erros bloqueiam o commit.

## 9. Consulta estratégica de Raid

A página Raid usa:

```text
API: https://avalon-raid-api.cleidisonlima20.workers.dev
Assets: https://gtales.top/assets
Referência: https://gtales.top/raids/focus
```

O cache local dura seis horas. A interface diferencia:

- feedback global da ação;
- status próximo aos filtros;
- estado persistente na área de resultados.

Quando a API falhar, manter cache válido, mensagem clara e links oficiais. Não transformar falha externa em erro dos dados locais do Hall.

## 10. Regras competitivas da Liga

Fluxo funcional:

1. selecionar membros e convidados;
2. escolher modo;
3. configurar equipes, quando necessário;
4. sortear participantes;
5. gerar chaves;
6. definir ou sortear mapas;
7. registrar vencedores e colocações;
8. avançar fases;
9. concluir o pódio;
10. exportar chaves e resultados.

Regras de blindagem:

- chaves exigem participantes oficialmente sorteados;
- remover participante invalida a ordem e a estrutura preparada;
- alterações em equipes manuais invalidam chaves anteriores;
- mapas exigem chaves válidas;
- mudar mapa durante batalha não reinicia o torneio;
- pódio final é renderizado apenas na seção oficial;
- regras de bracket e Survival permanecem em `liga.js`.

Autenticação, publicação, arquivos e encerramento estão detalhados em [`LIGA_FIREBASE.md`](LIGA_FIREBASE.md).
