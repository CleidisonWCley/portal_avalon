#!/usr/bin/env python3
"""Promove uma raid validada ao Portal Avalon com um único comando, de forma segura.

Uso (na raiz do repositório):

    python tools/promover_raid.py --raid 145              # simula, mostra o resumo e pergunta
    python tools/promover_raid.py --raid 145 --simular    # só simula: nada é gravado
    python tools/promover_raid.py --raid 145 --sim        # promove sem perguntar
    python tools/promover_raid.py                         # usa a raid validada mais recente ainda não promovida

O que o comando faz, nesta ordem:

 1. confere o relatório do OCR (status "validada", 0 pendências, 0 erros, ainda não promovida);
 2. SIMULA a promoção numa cópia temporária de ``web/data/raids`` e valida o resultado;
 3. confere que as bases anteriores (usadas na média dos jogadores) foram preservadas;
 4. mostra o resumo e pede confirmação (``--sim`` dispensa);
 5. faz backup dos JSONs publicados, promove de verdade e valida de novo;
 6. se qualquer etapa falhar depois de gravar, restaura o backup (nada fica pela metade).

A lógica de rotação do histórico continua em ``promote_raid_history.py`` (testada); este
comando apenas a envolve com as travas acima. Os JSONs de ``ocr/guild-rank-ocr/output/json``
nunca são apagados: eles alimentam a comparação de elenco e a média dos jogadores.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
OCR_JSON = ROOT / "ocr" / "guild-rank-ocr" / "output" / "json"
WEB_RAIDS = ROOT / "web" / "data" / "raids"

ARQUIVOS_PUBLICADOS = ("raid_history.json", "raid_atual.json", "raid_anterior.json")

for fluxo in (sys.stdout, sys.stderr):
    try:
        fluxo.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass


def executar(comando: list[str]) -> subprocess.CompletedProcess:
    """Roda um script filho lendo a saída SEMPRE em UTF-8.

    No Windows o Python filho escreve no código de página do console (cp1252) quando a
    saída é capturada; decodificar isso como UTF-8 quebrava a leitura (stdout vazio).
    Forçar UTF-8 no filho e decodificar com ``errors="replace"`` elimina o problema.
    """
    ambiente = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    return subprocess.run(
        comando, capture_output=True, text=True, encoding="utf-8", errors="replace", env=ambiente,
    )


class Bloqueio(Exception):
    """Motivo pelo qual a promoção não pode seguir (nada foi gravado)."""


def ler_json(caminho: Path) -> dict:
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except FileNotFoundError as erro:
        raise Bloqueio(f"Arquivo não encontrado: {caminho}") from erro
    except ValueError as erro:
        raise Bloqueio(f"JSON inválido em {caminho}: {erro}") from erro


def numero_da_raid(payload: dict) -> int | None:
    valor = (payload.get("raid") or {}).get("number")
    if valor is None:
        valor = (payload.get("resumo") or {}).get("raidNumber")
    try:
        return int(valor) if valor is not None else None
    except (TypeError, ValueError):
        return None


def raid_publicada_atual(pasta: Path | None = None) -> int:
    numero = numero_da_raid(ler_json((pasta or WEB_RAIDS) / "raid_atual.json"))
    if numero is None:
        raise Bloqueio("raid_atual.json publicado não possui raidNumber.")
    return numero


def descobrir_raid(pasta_json: Path | None = None, atual: int | None = None) -> int:
    """Maior raid com relatório validado e ainda não promovida (acima da publicada)."""
    pasta_json = pasta_json or OCR_JSON
    candidatas = []
    for caminho in pasta_json.glob("raid_*_relatorio.json"):
        casado = re.fullmatch(r"raid_(\d+)_relatorio\.json", caminho.name)
        if not casado:
            continue
        numero = int(casado.group(1))
        relatorio = ler_json(caminho)
        if relatorio.get("status") == "validada" and not relatorio.get("promovida") and (atual is None or numero > atual):
            candidatas.append(numero)
    if not candidatas:
        raise Bloqueio("Nenhuma raid validada e ainda não promovida em ocr/guild-rank-ocr/output/json.")
    return max(candidatas)


def conferir_relatorio(raid: int, pasta_json: Path | None = None, atual: int | None = None) -> tuple[dict, dict]:
    """Pré-checagens que bloqueiam a promoção antes de qualquer cópia ou escrita."""
    pasta_json = pasta_json or OCR_JSON
    caminho_raid = pasta_json / f"raid_{raid}.json"
    caminho_relatorio = pasta_json / f"raid_{raid}_relatorio.json"
    payload = ler_json(caminho_raid)
    relatorio = ler_json(caminho_relatorio)

    problemas = []
    if relatorio.get("status") != "validada":
        problemas.append(f"status do relatório é '{relatorio.get('status')}' (esperado: validada)")
    if int(relatorio.get("registrosPendentes") or 0) != 0:
        problemas.append(f"{relatorio.get('registrosPendentes')} registro(s) pendente(s) de revisão")
    if relatorio.get("erros"):
        problemas.append(f"{len(relatorio['erros'])} erro(s) no relatório: " + "; ".join(map(str, relatorio["erros"]))[:300])
    if relatorio.get("promovida") is True:
        problemas.append("esta raid já está marcada como promovida")
    if numero_da_raid(payload) != raid or int(relatorio.get("raidNumber") or 0) != raid:
        problemas.append(f"o número da raid nos arquivos não confere com --raid {raid}")
    if not payload.get("membros"):
        problemas.append("o JSON da raid não possui membros")
    if atual is not None and raid <= atual:
        problemas.append(f"a Raid {raid} não é superior à Raid atual publicada ({atual})")
    if problemas:
        raise Bloqueio(f"Promoção da Raid {raid} bloqueada: " + " | ".join(problemas) + ".")
    return payload, relatorio


def executar_promocao(raid: int, pasta_web: Path, caminho_relatorio: Path) -> str:
    """Chama promote_raid_history.py apontando para ``pasta_web`` e devolve a saída."""
    comando = [
        sys.executable, str(TOOLS / "promote_raid_history.py"),
        "--new-current", str(OCR_JSON / f"raid_{raid}.json"),
        "--history", str(pasta_web / "raid_history.json"),
        "--published-current", str(pasta_web / "raid_atual.json"),
        "--published-previous", str(pasta_web / "raid_anterior.json"),
        "--report", str(caminho_relatorio),
    ]
    resultado = executar(comando)
    if resultado.returncode != 0:
        detalhe = ((resultado.stderr or "") or (resultado.stdout or "")).strip().splitlines()
        raise Bloqueio("promote_raid_history.py falhou: " + (detalhe[-1] if detalhe else f"código {resultado.returncode}"))
    return resultado.stdout or ""


def validar_publicado(pasta_web: Path) -> str:
    resultado = executar([
        sys.executable, str(TOOLS / "validate_raid_history.py"),
        "--history", str(pasta_web / "raid_history.json"),
        "--current", str(pasta_web / "raid_atual.json"),
    ])
    saida = ((resultado.stdout or "") + (resultado.stderr or "")).strip()
    if resultado.returncode != 0:
        raise Bloqueio("validate_raid_history.py reprovou o resultado: " + " | ".join(saida.splitlines()[-4:]))
    return saida.splitlines()[-1] if saida else "ok"


def resumo_historico(pasta_web: Path) -> dict[int, list]:
    """{numero_da_raid: membros} do histórico publicado (somente raids numeradas)."""
    historico = ler_json(pasta_web / "raid_history.json")
    return {
        int(raid["raidNumber"]): raid.get("members", [])
        for raid in historico.get("raids", [])
        if raid.get("raidNumber") is not None
    }


def conferir_bases_preservadas(antes: dict[int, list], depois: dict[int, list], raid: int, limite: int) -> list[int]:
    """Garante que as bases anteriores continuam, intactas, no histórico (média dos jogadores).

    O histórico guarda no máximo ``limite`` raids: ao entrar a nova, só a mais antiga sai.
    Qualquer outra base que sumiu ou mudou de conteúdo bloqueia a promoção.
    """
    if raid not in depois:
        raise Bloqueio(f"a Raid {raid} não apareceu no histórico depois da promoção simulada.")
    esperadas = sorted((n for n in antes if n != raid), reverse=True)[: max(limite - 1, 0)]
    preservadas = []
    for numero in esperadas:
        if numero not in depois:
            raise Bloqueio(f"a base da Raid {numero} (usada na média) sumiu do histórico.")
        if depois[numero] != antes[numero]:
            raise Bloqueio(f"os dados da Raid {numero} (usados na média) foram alterados pela promoção.")
        preservadas.append(numero)
    return preservadas


def fazer_backup(destino: Path, relatorio: Path) -> None:
    destino.mkdir(parents=True, exist_ok=True)
    for nome in ARQUIVOS_PUBLICADOS:
        shutil.copy2(WEB_RAIDS / nome, destino / nome)
    shutil.copy2(relatorio, destino / relatorio.name)


def restaurar_backup(origem: Path, relatorio: Path) -> None:
    for nome in ARQUIVOS_PUBLICADOS:
        shutil.copy2(origem / nome, WEB_RAIDS / nome)
    shutil.copy2(origem / relatorio.name, relatorio)


def linha_elenco(payload: dict) -> str:
    elenco = payload.get("elenco") or {}
    c = elenco.get("contagens") or {}
    if not c:
        return ""
    return (
        f"Elenco: {c.get('atuais')} membros | permanecem {c.get('permanecem')} | saíram {c.get('saidos')} | "
        f"novos {c.get('novos')} | retornantes {c.get('retornantes')} | ausentes {c.get('ausentes')}"
    )


def promover(raid: int, simular: bool, sem_perguntar: bool) -> int:
    atual = raid_publicada_atual()
    payload, relatorio = conferir_relatorio(raid, atual=atual)
    caminho_relatorio = OCR_JSON / f"raid_{raid}_relatorio.json"
    historico_antes = ler_json(WEB_RAIDS / "raid_history.json")
    limite = int(historico_antes.get("settings", {}).get("maxStoredRaids", 4))
    antes = resumo_historico(WEB_RAIDS)

    # --- simulação em cópia temporária: o portal real não é tocado ---
    with tempfile.TemporaryDirectory(prefix="promover_raid_") as temporario:
        tmp = Path(temporario)
        pasta_sim = tmp / "raids"
        pasta_sim.mkdir()
        for nome in ARQUIVOS_PUBLICADOS:
            shutil.copy2(WEB_RAIDS / nome, pasta_sim / nome)
        relatorio_sim = tmp / caminho_relatorio.name
        shutil.copy2(caminho_relatorio, relatorio_sim)

        saida_sim = executar_promocao(raid, pasta_sim, relatorio_sim)
        validacao_sim = validar_publicado(pasta_sim)
        depois_sim = resumo_historico(pasta_sim)
        preservadas = conferir_bases_preservadas(antes, depois_sim, raid, limite)
        saiu_da_janela = sorted(set(antes) - set(depois_sim))

    print(f"Simulação da Raid {raid}: OK ({validacao_sim.strip()})")
    print(f"  Raid atual publicada: {atual}  ->  passa a ser a anterior")
    print(f"  Histórico depois: Raid {raid} (atual), " + ", ".join(f"Raid {n}" for n in preservadas))
    if saiu_da_janela:
        print(
            "  Sai da janela de " + str(limite) + " raids: " + ", ".join(f"Raid {n}" for n in saiu_da_janela)
            + " (o JSON dela continua em ocr/guild-rank-ocr/output/json)"
        )
    resumo = payload.get("resumo", {})
    print(f"  Participantes: {resumo.get('participantes')} | ausentes: {resumo.get('ausentes')} | dano total: {resumo.get('dano_total_guilda')}")
    elenco = linha_elenco(payload)
    if elenco:
        print("  " + elenco)
    for linha in saida_sim.strip().splitlines():
        if linha.startswith("Dano total"):
            print("  " + linha)

    if simular:
        print("\nModo --simular: nada foi gravado no portal.")
        return 0

    if not sem_perguntar:
        try:
            resposta = input(f"\nPromover a Raid {raid} ao portal agora? [s/N] ").strip().lower()
        except EOFError:
            resposta = ""
        if resposta not in {"s", "sim", "y", "yes"}:
            print("Promoção cancelada. Nada foi gravado.")
            return 2

    # --- promoção real, com backup e restauração automática ---
    with tempfile.TemporaryDirectory(prefix="promover_backup_") as temporario:
        backup = Path(temporario)
        fazer_backup(backup, caminho_relatorio)
        try:
            executar_promocao(raid, WEB_RAIDS, caminho_relatorio)
            validar_publicado(WEB_RAIDS)
            depois = resumo_historico(WEB_RAIDS)
            preservadas = conferir_bases_preservadas(antes, depois, raid, limite)
            if raid_publicada_atual() != raid:
                raise Bloqueio("raid_atual.json não ficou com a raid promovida.")
        except Exception as erro:
            restaurar_backup(backup, caminho_relatorio)
            print(f"[ERRO] {erro}")
            print("Os arquivos publicados e o relatório foram restaurados ao estado anterior.")
            return 1

    anterior = ler_json(WEB_RAIDS / "raid_anterior.json")
    numero_anterior = numero_da_raid(anterior) or atual
    print()
    print(
        f"Raid promovida: {raid} - Raid anterior: {numero_anterior} - "
        "bases anteriores preservadas para a média: " + ", ".join(f"Raid {n}" for n in preservadas)
    )
    print(f"Histórico publicado: {len(depois)} raids (limite {limite}). Validação final: OK.")
    print("Próximo passo: revisar o portal localmente e fazer o commit.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Promove uma raid validada ao portal, com simulação, backup e validação.")
    parser.add_argument("--raid", type=int, help="Número da raid a promover (padrão: a validada mais recente ainda não promovida)")
    grupo = parser.add_mutually_exclusive_group()
    grupo.add_argument("--simular", action="store_true", help="Somente simula e valida; não grava nada no portal")
    grupo.add_argument("--sim", action="store_true", help="Promove sem pedir confirmação")
    args = parser.parse_args(argv)
    try:
        raid = args.raid if args.raid is not None else descobrir_raid(atual=raid_publicada_atual())
        return promover(raid, simular=args.simular, sem_perguntar=args.sim)
    except Bloqueio as erro:
        print(f"[BLOQUEADO] {erro}")
        print("Nada foi gravado.")
        return 2


if __name__ == "__main__":
    sys.exit(main())
