"""Elenco da guilda: quem permanece, saiu, é novo ou retornou.

``NOMES_VALIDOS`` (``src/config.py``) é a ÚNICA fonte da verdade do elenco: o
líder escreve ali, antes de rodar o OCR, os nicks de quem está na guilda nesta
raid. O código não adivinha entradas nem saídas; ele CONTA a partir da lista e
conta de volta ao desenvolvedor, no terminal, o que reconheceu ao compará-la
com o histórico (``output/json/raid_*.json`` e o histórico publicado):

    permanecem   estavam na raid anterior e continuam em NOMES_VALIDOS
    saíram       estavam na raid anterior e NÃO estão mais em NOMES_VALIDOS
    novos        estão em NOMES_VALIDOS e nunca apareceram em raid anterior
    retornantes  estão em NOMES_VALIDOS, não estavam na raid anterior, mas já
                 estiveram em alguma raid mais antiga
    ausentes     estão em NOMES_VALIDOS mas não aparecem no ranking: entram
                 como 0/21 (o ranking do jogo não lista quem não atacou)

Regras de segurança (bloqueiam a promoção):
    - nome no ranking que não consta em NOMES_VALIDOS (membro novo esquecido,
      ou nick lido errado): a linha fica pendente, com a leitura do OCR;
    - elenco acima da capacidade da guilda ou com nomes duplicados/colados.

Uso isolado (sem OCR), para auditar qualquer raid já processada:

    python -m src.utils.elenco --raid 144
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path

from src.config import (
    CAPACIDADE_GUILDA,
    DIR_DADOS_WEB_RAIDS,
    DIR_JSON_RAIDS,
    FREQUENCIA_PADRAO_AUSENTE,
    NOMES_VALIDOS,
    STATUS_DANO_SUSPEITO,
    STATUS_FREQUENCIA_SUSPEITA,
    STATUS_REVISAR,
)
from src.utils.name_matcher import corrigir_nome_detalhado
from src.utils.postprocess import parse_int

ESQUEMA_ELENCO = 2


# ============================================================
# HISTÓRICO
# ============================================================

def _entrada_ocr(membro: dict) -> dict:
    return {
        "dano": parse_int(membro.get("dano")),
        "frequencia": membro.get("frequencia"),
        "status_participacao": membro.get("status_participacao"),
    }


def _entrada_web(membro: dict) -> dict:
    return {
        "dano": int(membro.get("damage") or membro.get("dano") or 0),
        "frequencia": membro.get("frequency") or membro.get("frequencia"),
        "status_participacao": membro.get("status_participacao"),
    }


def _numero_do_payload(payload: dict) -> int | None:
    valor = (payload.get("raid") or {}).get("number")
    if valor is None:
        valor = (payload.get("resumo") or {}).get("raidNumber")
    try:
        return int(valor) if valor is not None else None
    except (TypeError, ValueError):
        return None


def _ler_json(caminho: Path) -> dict | None:
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def carregar_historico(
    raid_numero: int,
    dir_json: Path = DIR_JSON_RAIDS,
    dir_web: Path = DIR_DADOS_WEB_RAIDS,
) -> tuple[dict[int, dict[str, dict]], dict[int, str], list[str]]:
    """Lê os membros de todas as raids ANTERIORES à informada.

    Devolve ``(raids, fontes, avisos)`` com ``raids = {numero: {nome: {...}}}``.
    A própria raid (e qualquer número maior) nunca entra: um JSON antigo da
    raid sendo reprocessada não pode contaminar o elenco dela mesma.

    Prioridade quando a mesma raid existe em mais de uma fonte (a última vence):
    histórico publicado < raid_anterior/raid_atual publicadas < ``output/json``.
    Raids de ``output/json`` cujo relatório não está "validada" são ignoradas.
    """
    raids: dict[int, dict[str, dict]] = {}
    fontes: dict[int, str] = {}
    avisos: list[str] = []

    def registrar(numero, membros: dict, fonte: str) -> None:
        if numero is None or numero >= raid_numero or not membros:
            return
        raids[numero] = membros
        fontes[numero] = fonte

    # 1) histórico publicado pelo portal
    historico = _ler_json(Path(dir_web) / "raid_history.json")
    for raid in (historico or {}).get("raids", []):
        numero = raid.get("raidNumber")
        membros = {m["name"]: _entrada_web(m) for m in raid.get("members", []) if m.get("name")}
        registrar(int(numero) if numero is not None else None, membros, "web/raid_history.json")

    # 2) raid_anterior e raid_atual publicadas
    for arquivo in ("raid_anterior.json", "raid_atual.json"):
        payload = _ler_json(Path(dir_web) / arquivo)
        if payload:
            membros = {m["nome"]: _entrada_ocr(m) for m in payload.get("membros", []) if m.get("nome")}
            registrar(_numero_do_payload(payload), membros, f"web/{arquivo}")

    # 3) artefatos do OCR (fonte mais completa: inclui ausentes)
    pasta = Path(dir_json)
    if pasta.exists():
        for caminho in sorted(pasta.glob("raid_*.json")):
            casado = re.fullmatch(r"raid_(\d+)\.json", caminho.name)
            if not casado:
                continue
            numero = int(casado.group(1))
            if numero >= raid_numero:
                continue
            relatorio = _ler_json(pasta / f"raid_{numero}_relatorio.json")
            if relatorio and relatorio.get("status") not in (None, "validada"):
                avisos.append(f"Raid {numero} ignorada no histórico: relatório com status '{relatorio.get('status')}'.")
                continue
            payload = _ler_json(caminho)
            if payload:
                membros = {m["nome"]: _entrada_ocr(m) for m in payload.get("membros", []) if m.get("nome")}
                registrar(numero, membros, f"output/json/{caminho.name}")

    return raids, fontes, avisos


# ============================================================
# VALIDAÇÃO DA LISTA ESCRITA À MÃO (NOMES_VALIDOS)
# ============================================================

def validar_elenco(nomes: list[str] | tuple[str, ...]) -> list[str]:
    """Erros da lista de nomes escrita à mão, antes de qualquer OCR.

    Pega os descuidos típicos de editar a lista: nome repetido, espaço sobrando,
    vírgula faltando (dois nicks colados em um só) e elenco maior que a guilda.
    """
    erros: list[str] = []
    nomes = list(nomes)
    if not nomes:
        return ["NOMES_VALIDOS está vazio."]

    vistos: dict[str, str] = {}
    for nome in nomes:
        if not isinstance(nome, str) or not nome.strip():
            erros.append(f"NOMES_VALIDOS tem uma entrada vazia ou inválida: {nome!r}.")
            continue
        if nome != nome.strip():
            erros.append(f"NOMES_VALIDOS: '{nome}' tem espaço sobrando no começo ou no fim.")
        chave = nome.strip().casefold()
        if chave in vistos:
            erros.append(f"NOMES_VALIDOS: '{nome}' repetido (já existe '{vistos[chave]}').")
        vistos.setdefault(chave, nome)

    conjunto = set(nomes)
    for a in nomes:
        for b in nomes:
            if a != b and (a + b) in conjunto:
                erros.append(f"NOMES_VALIDOS: '{a + b}' parece '{a}' + '{b}' colados (vírgula faltando?).")
    if len(vistos) > CAPACIDADE_GUILDA:
        erros.append(f"NOMES_VALIDOS tem {len(vistos)} nomes e a guilda comporta {CAPACIDADE_GUILDA}.")
    return list(dict.fromkeys(erros))


# ============================================================
# CONTEXTO (entrada para o OCR e para a análise)
# ============================================================

@dataclass
class ContextoElenco:
    raid: int
    raid_anterior: int | None
    roster_atual: list[str]              # NOMES_VALIDOS: quem está na guilda nesta raid
    roster_anterior: list[str]           # quem estava na raid anterior (histórico)
    nomes_historicos: list[str]          # já estiveram em alguma raid, mas não na anterior
    historico: dict[int, dict[str, dict]]
    fontes: dict[int, str]
    fonte_elenco: str                    # "historico" ou "config_base" (sem histórico)
    avisos: list[str] = field(default_factory=list)

    def resolver_nome(self, texto: str) -> dict:
        """Resolve um nome lido contra o elenco declarado em NOMES_VALIDOS.

        Aliases e fuzzy protegido valem só para membros do elenco: o alias de
        quem saiu da lista não pode \"roubar\" a leitura de outra linha.
        """
        return corrigir_nome_detalhado(texto, self.roster_atual)


def construir_contexto(
    raid_numero: int,
    nomes_validos: list[str] | None = None,
    dir_json: Path = DIR_JSON_RAIDS,
    dir_web: Path = DIR_DADOS_WEB_RAIDS,
) -> ContextoElenco:
    """Monta o contexto de uma raid: elenco declarado + histórico para comparar.

    ``nomes_validos`` existe para testes e auditorias; por padrão vem do config.
    """
    raids, fontes, avisos = carregar_historico(raid_numero, dir_json, dir_web)
    roster_atual = list(dict.fromkeys(NOMES_VALIDOS if nomes_validos is None else nomes_validos))

    if raids:
        raid_anterior = max(raids)
        roster_anterior = list(raids[raid_anterior])
        vistos = set(roster_anterior)
        historicos: list[str] = []
        for numero in sorted(raids, reverse=True):
            for nome in raids[numero]:
                if nome not in vistos:
                    vistos.add(nome)
                    historicos.append(nome)
        fonte = "historico"
    else:
        raid_anterior = None
        roster_anterior, historicos = [], []
        fonte = "config_base"
        avisos.append(
            "Nenhuma raid anterior encontrada: não há como comparar o elenco. "
            "Saídas, novos e retornantes não podem ser reconhecidos nesta execução."
        )

    return ContextoElenco(
        raid=int(raid_numero),
        raid_anterior=raid_anterior,
        roster_atual=roster_atual,
        roster_anterior=roster_anterior,
        nomes_historicos=historicos,
        historico=raids,
        fontes=fontes,
        fonte_elenco=fonte,
        avisos=avisos,
    )


# ============================================================
# EVIDÊNCIAS POR MEMBRO
# ============================================================

def _ultima_participacao(ctx: ContextoElenco, nome: str) -> dict | None:
    for numero in sorted(ctx.historico, reverse=True):
        entrada = ctx.historico[numero].get(nome)
        if entrada and entrada["dano"] > 0:
            return {"raid": numero, "dano": entrada["dano"], "frequencia": entrada["frequencia"]}
    return None


def _ausencias_consecutivas(ctx: ContextoElenco, nome: str) -> int:
    """Quantas raids seguidas sem atacar, contando a atual (que é a que falta)."""
    total = 1
    for numero in sorted(ctx.historico, reverse=True):
        entrada = ctx.historico[numero].get(nome)
        if entrada is not None and entrada["dano"] <= 0:
            total += 1
        else:
            break
    return total


def _ultima_raid_no_elenco(ctx: ContextoElenco, nome: str) -> int | None:
    presentes = [n for n, membros in ctx.historico.items() if nome in membros]
    return max(presentes) if presentes else None


def _formatar_dano(valor: int) -> str:
    return f"{valor:,}".replace(",", ".")


# ============================================================
# CLASSIFICAÇÃO (compartilhada entre o OCR e a auditoria isolada)
# ============================================================

def classificar_elenco(ctx: ContextoElenco, encontrados: dict[str, dict]) -> dict:
    """Compara NOMES_VALIDOS com o histórico e com o ranking e monta o bloco ``elenco``.

    ``encontrados`` é ``{nome: {"dano", "frequencia", "imagem", "linha"}}`` e
    contém somente quem aparece no ranking (e já foi resolvido contra o elenco).
    Nada aqui altera o elenco: tudo vira informação e aviso para o desenvolvedor.
    """
    atual = list(ctx.roster_atual)
    atual_set = set(atual)
    tem_base = ctx.fonte_elenco == "historico"
    anterior_set = set(ctx.roster_anterior) if tem_base else set(atual)
    historicos = set(ctx.nomes_historicos)
    avisos: list[str] = []
    erros: list[str] = []

    ordenados = sorted(encontrados, key=lambda n: (-int(encontrados[n].get("dano") or 0), n))
    posicao = {nome: indice for indice, nome in enumerate(ordenados, start=1)}
    ausentes = [n for n in atual if n not in encontrados]
    ordem_atual = ordenados + ausentes

    def info(nome: str) -> dict:
        if nome not in encontrados:
            return {"nome": nome, "posicao": None, "frequencia": FREQUENCIA_PADRAO_AUSENTE, "dano": 0}
        dados = encontrados[nome]
        saida = {
            "nome": nome,
            "posicao": posicao[nome],
            "frequencia": dados.get("frequencia"),
            "dano": int(dados.get("dano") or 0),
        }
        if dados.get("imagem"):
            saida["imagem"] = dados["imagem"]
            saida["linha"] = dados.get("linha")
        return saida

    permanecem = [info(n) for n in ordem_atual if n in anterior_set]

    retornantes = []
    for nome in ordem_atual:
        if nome in anterior_set or nome not in historicos:
            continue
        item = info(nome)
        ultima = _ultima_raid_no_elenco(ctx, nome)
        item["ultimaRaidNoElenco"] = ultima
        if ultima is not None and ctx.raid_anterior is not None:
            item["raidsForaDoElenco"] = ctx.raid_anterior - ultima
        retornantes.append(item)

    novos = [info(n) for n in ordem_atual if n not in anterior_set and n not in historicos]

    saidos = []
    if tem_base:
        for nome in ctx.roster_anterior:
            if nome in atual_set:
                continue
            ultima = _ultima_participacao(ctx, nome)
            saidos.append({
                "nome": nome,
                "ultimaRaidComDano": ultima["raid"] if ultima else None,
                "ultimoDano": ultima["dano"] if ultima else 0,
                "ultimaFrequencia": ultima["frequencia"] if ultima else None,
            })

    # --- feedback para o desenvolvedor: o que a automação reconheceu ---
    for item in saidos:
        detalhe = f" (última participação: {item['ultimaFrequencia']}, Raid {item['ultimaRaidComDano']})" if item["ultimaRaidComDano"] else ""
        avisos.append(
            f"SAIU: {item['nome']} estava na Raid {ctx.raid_anterior} e não está mais em NOMES_VALIDOS{detalhe}."
        )
    for item in novos:
        onde = (
            f"posição {item['posicao']}, {item['frequencia']}, dano {_formatar_dano(item['dano'])}"
            if item["posicao"] else "não apareceu no ranking: entra como 0/21"
        )
        avisos.append(f"NOVO: {item['nome']} está em NOMES_VALIDOS e nunca apareceu em raid anterior ({onde}).")
    for item in retornantes:
        avisos.append(
            f"RETORNANTE: {item['nome']} não estava na Raid {ctx.raid_anterior}, mas já esteve no elenco "
            f"(última vez: Raid {item.get('ultimaRaidNoElenco')})."
        )
    for nome in ausentes:
        consecutivas = _ausencias_consecutivas(ctx, nome)
        extra = f" Já são {consecutivas} raids seguidas sem atacar." if consecutivas >= 3 else ""
        avisos.append(
            f"AUSENTE: {nome} está em NOMES_VALIDOS mas não aparece no ranking: entra como 0/21. "
            f"Se ele saiu da guilda, remova-o de NOMES_VALIDOS.{extra}"
        )

    if len(atual) > CAPACIDADE_GUILDA:
        erros.append(f"Elenco com {len(atual)} membros excede a capacidade da guilda ({CAPACIDADE_GUILDA}).")
    if not encontrados:
        erros.append("Nenhum membro identificado no ranking.")

    return {
        "esquema": ESQUEMA_ELENCO,
        "raid": ctx.raid,
        "raidAnterior": ctx.raid_anterior,
        "fonteElenco": ctx.fonte_elenco,
        "fontesHistorico": {str(n): ctx.fontes[n] for n in sorted(ctx.fontes)},
        "contagens": {
            "atuais": len(atual),
            "permanecem": len(permanecem),
            "saidos": len(saidos),
            "novos": len(novos),
            "retornantes": len(retornantes),
            "ausentes": len(ausentes),
        },
        "atuais": ordem_atual,
        "permanecem": permanecem,
        "saidos": saidos,
        "novos": novos,
        "retornantes": retornantes,
        "ausentes": ausentes,
        "avisos": avisos,
        "erros": erros,
    }


# ============================================================
# ANÁLISE DAS LINHAS DO OCR
# ============================================================

@dataclass
class ResultadoElenco:
    registros: list[dict]
    roster: list[str]
    elenco: dict
    erros: list[str]
    avisos: list[str]


def _partes(status: str) -> list[str]:
    return [p.strip() for p in (status or "").split(";") if p.strip()]


def _distancia_continuidade(dano: int, referencia: int) -> float:
    if dano <= 0 or referencia <= 0:
        return math.inf
    return abs(math.log(dano / referencia))


def analisar_elenco(registros: list[dict], ctx: ContextoElenco) -> ResultadoElenco:
    """Cruza as linhas lidas pelo OCR com o elenco declarado em NOMES_VALIDOS.

    - Linha cujo nome não casou com ninguém do elenco fica PENDENTE e gera erro
      explicando o que fazer (adicionar o nick a NOMES_VALIDOS, se for membro
      novo). A automação nunca cadastra ninguém sozinha.
    - Duas linhas disputando o mesmo nome com danos diferentes são resolvidas pela
      continuidade com o dano da raid anterior; a perdedora fica pendente.
    - Quem está em NOMES_VALIDOS e não aparece no ranking entra como ausente (0/21).
    """
    linhas = deepcopy(registros)
    avisos: list[str] = list(ctx.avisos)
    erros: list[str] = []

    # 1) nomes não resolvidos: pendência explicada (nunca aceitos automaticamente)
    for linha in linhas:
        partes = _partes(linha.get("status"))
        if STATUS_REVISAR not in partes:
            continue
        local = f"{linha.get('imagem_origem')} linha {linha.get('linha')}"
        if STATUS_DANO_SUSPEITO in partes or STATUS_FREQUENCIA_SUSPEITA in partes:
            avisos.append(f"{local}: nome não reconhecido e dano/frequência duvidosos; mantida como pendente.")
            continue
        lido = (linha.get("nome_candidato") or linha.get("nome_ocr") or linha.get("nome") or "").strip()
        votos = int(linha.get("nome_candidato_votos") or 0)
        total = int(linha.get("nome_candidato_leituras") or 0)
        leitura = f"leitura do OCR: {lido!r}, {votos}/{total} leituras" if total else f"leitura do OCR: {lido!r}"
        erros.append(
            f"{local}: nome fora de NOMES_VALIDOS ({leitura}). Se é membro novo, adicione o nick em "
            "NOMES_VALIDOS (src/config.py) e, se tiver caracteres que o Tesseract não lê, um alias em "
            "ALIASES_MEMBROS; confira o recorte em output/revisao/."
        )

    # 1b) membro NOVO reconhecido só por semelhança: a grafia vem da lista digitada,
    # e sem histórico não há como validá-la. Um erro de digitação em NOMES_VALIDOS
    # (ex.: "Adotados" em vez de "Adotadoss") seria aceito em silêncio pelo fuzzy.
    if ctx.fonte_elenco == "historico":
        conhecidos = set(ctx.roster_anterior) | set(ctx.nomes_historicos)
        avisados: set[str] = set()
        for linha in linhas:
            nome = linha.get("nome")
            if linha.get("nome_metodo") != "fuzzy" or not nome or nome in conhecidos or nome in avisados:
                continue
            avisados.add(nome)
            erros.append(
                f"{linha.get('imagem_origem')} linha {linha.get('linha')}: '{nome}' (NOMES_VALIDOS) é membro novo e só "
                f"casou por semelhança com a leitura do OCR {str(linha.get('nome_lido') or '').strip()!r}. Confira a grafia "
                "exata no jogo: se NOMES_VALIDOS tiver erro de digitação, corrija; se for ruído do OCR, "
                "cadastre a leitura em ALIASES_MEMBROS."
            )

    # 2) duas linhas com o mesmo nome e danos diferentes: continuidade com a raid anterior
    por_nome: dict[str, list[dict]] = defaultdict(list)
    for linha in linhas:
        if linha.get("nome") and STATUS_REVISAR not in _partes(linha.get("status")):
            por_nome[linha["nome"]].append(linha)
    for nome, grupo in por_nome.items():
        distintas = {(parse_int(l.get("dano")), str(l.get("frequencia"))) for l in grupo}
        if len(distintas) <= 1:
            continue                                  # mesma linha fotografada duas vezes
        ultima = _ultima_participacao(ctx, nome)
        if not ultima:
            avisos.append(f"{nome}: lido em linhas com danos diferentes e sem histórico para decidir.")
            continue
        vencedora = min(grupo, key=lambda l: _distancia_continuidade(parse_int(l.get("dano")), ultima["dano"]))
        chave_vencedora = (parse_int(vencedora.get("dano")), str(vencedora.get("frequencia")))
        for linha in grupo:
            if (parse_int(linha.get("dano")), str(linha.get("frequencia"))) == chave_vencedora:
                continue
            linha["status"] = ";".join([*_partes(linha.get("status")), STATUS_REVISAR])
            avisos.append(
                f"{linha.get('imagem_origem')} linha {linha.get('linha')}: disputava o nome '{nome}' com "
                f"{vencedora.get('imagem_origem')} linha {vencedora.get('linha')}; ficou com a mais próxima do dano "
                f"da Raid {ultima['raid']} e esta ficou pendente."
            )

    # 3) quem aparece no ranking (só entra quem está em NOMES_VALIDOS: defesa extra
    # para linhas já resolvidas por outro elenco; a lista nunca é ampliada aqui)
    permitidos = set(ctx.roster_atual)
    encontrados: dict[str, dict] = {}
    for linha in linhas:
        nome = linha.get("nome")
        if not nome or STATUS_REVISAR in _partes(linha.get("status")):
            continue
        if nome not in permitidos:
            erros.append(
                f"{linha.get('imagem_origem')} linha {linha.get('linha')}: nome fora de NOMES_VALIDOS: '{nome}'. "
                "Se é membro novo, adicione o nick em NOMES_VALIDOS (src/config.py)."
            )
            continue
        dano = parse_int(linha.get("dano"))
        atual = encontrados.get(nome)
        if atual is not None and atual["dano"] >= dano:
            continue
        encontrados[nome] = {
            "dano": dano,
            "frequencia": linha.get("frequencia"),
            "imagem": linha.get("imagem_origem"),
            "linha": linha.get("linha"),
        }

    elenco = classificar_elenco(ctx, encontrados)
    erros.extend(elenco.pop("erros"))
    avisos.extend(elenco["avisos"])
    elenco["avisos"] = avisos
    return ResultadoElenco(
        registros=linhas,
        roster=list(elenco["atuais"]),
        elenco=elenco,
        erros=erros,
        avisos=avisos,
    )


# ============================================================
# AUDITORIA ISOLADA (sem OCR)
# ============================================================

def auditar_raid(raid_numero: int, dir_json: Path = DIR_JSON_RAIDS, dir_web: Path = DIR_DADOS_WEB_RAIDS) -> dict:
    """Recalcula o elenco de uma raid já processada a partir do seu JSON."""
    payload = _ler_json(Path(dir_json) / f"raid_{raid_numero}.json")
    if payload is None:
        raise FileNotFoundError(f"output/json/raid_{raid_numero}.json não encontrado.")
    nomes, encontrados = [], {}
    for membro in payload.get("membros", []):
        nome = membro.get("nome")
        if not nome:
            continue
        nomes.append(nome)
        if parse_int(membro.get("dano")) > 0:
            encontrados[nome] = {
                "dano": parse_int(membro.get("dano")),
                "frequencia": membro.get("frequencia"),
                "imagem": membro.get("imagem_origem") or None,
                "linha": membro.get("linha"),
            }
    ctx = construir_contexto(raid_numero, nomes_validos=nomes, dir_json=dir_json, dir_web=dir_web)
    return classificar_elenco(ctx, encontrados)


# ============================================================
# FEEDBACK NO TERMINAL
# ============================================================

def imprimir_resumo(elenco: dict) -> None:
    """Mostra ao desenvolvedor o que a automação reconheceu ao comparar o elenco."""
    c = elenco["contagens"]
    ant = elenco["raidAnterior"]
    base = f"comparado com a Raid {ant}" if ant is not None else "sem raid anterior para comparar"
    print(f"Elenco da Raid {elenco['raid']} ({base}; fonte: NOMES_VALIDOS)")
    print(
        f"  no elenco {c['atuais']} | permanecem {c['permanecem']} | saíram {c['saidos']} | "
        f"novos {c['novos']} | retornantes {c['retornantes']} | ausentes no ranking {c['ausentes']}"
    )
    for item in elenco["saidos"]:
        ultima = f" (última: Raid {item['ultimaRaidComDano']}, {item['ultimaFrequencia']})" if item["ultimaRaidComDano"] else ""
        print(f"  [SAIU]       {item['nome']}{ultima}")
    for item in elenco["novos"]:
        if item["posicao"]:
            print(f"  [NOVO]       {item['nome']} (posição {item['posicao']}, {item['frequencia']}, dano {_formatar_dano(item['dano'])})")
        else:
            print(f"  [NOVO]       {item['nome']} (não apareceu no ranking: 0/21)")
    for item in elenco["retornantes"]:
        print(f"  [RETORNOU]   {item['nome']} (última no elenco: Raid {item.get('ultimaRaidNoElenco')})")
    for nome in elenco["ausentes"]:
        print(f"  [AUSENTE]    {nome} (em NOMES_VALIDOS, fora do ranking: 0/21)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audita o elenco (permanecem/saíram/novos/retornantes) de uma raid.")
    parser.add_argument("--raid", required=True, type=int)
    parser.add_argument("--json", action="store_true", help="Imprime o bloco completo em JSON")
    args = parser.parse_args(argv)
    try:
        elenco = auditar_raid(args.raid)
    except FileNotFoundError as erro:
        print(f"[ERRO] {erro}")
        return 2
    if args.json:
        print(json.dumps(elenco, ensure_ascii=False, indent=2))
    else:
        imprimir_resumo(elenco)
    return 0


if __name__ == "__main__":
    sys.exit(main())
