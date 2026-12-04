from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

from src.config import (
    CAPACIDADE_GUILDA,
    DIR_IMAGENS_RAID,
    EXTENSOES_IMAGEM,
    MAXIMO_IMAGENS,
    NOMES_VALIDOS,
    NUMERO_LINHAS,
    PADRAO_NOME_IMAGEM,
)
from src.ocr.extractor import numero_linhas_padrao_para_imagem, processar_imagem
from src.utils.elenco import analisar_elenco, construir_contexto, imprimir_resumo, validar_elenco
from src.utils.export import exportar_csv
from src.utils.postprocess import (
    salvar_json,
    tratar_dados_ocr,
    validar_dados_tratados,
    verificar_ordem_ranking,
)
from src.utils.review import aplicar_correcoes_raid, correcoes_da_raid, correcoes_nao_aplicadas


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Processa screenshots de Raid da Avalon com saída identificada por número."
    )
    parser.add_argument("--raid", required=True, type=int, help="Número oficial da raid, ex.: 133")
    parser.add_argument("--ended-at", required=True, help="Data de encerramento no formato AAAA-MM-DD")
    parser.add_argument("--source", choices=["official", "estimated"], default="official")
    parser.add_argument(
        "--images-dir", type=Path, default=DIR_IMAGENS_RAID,
        help="Pasta com img1..img5 (padrão: assets/images)",
    )
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--force", action="store_true", help="Sobrescreve arquivos já existentes da mesma raid")
    return parser.parse_args()


def validar_data(valor: str) -> str:
    try:
        return date.fromisoformat(valor).isoformat()
    except ValueError as exc:
        raise ValueError("--ended-at deve usar o formato AAAA-MM-DD") from exc


def numero_pagina(caminho: Path) -> int:
    match = re.fullmatch(PADRAO_NOME_IMAGEM, caminho.name, flags=re.IGNORECASE)
    if not match:
        raise ValueError(f"Nome de imagem inválido: {caminho.name}")
    return int(match.group(1))


def listar_imagens(pasta: Path) -> list[Path]:
    if not pasta.exists():
        raise ValueError(f"Pasta de imagens não encontrada: {pasta}")

    arquivos_imagem = [
        item for item in pasta.iterdir()
        if item.is_file() and item.suffix.lower() in EXTENSOES_IMAGEM
    ]
    invalidas = [item.name for item in arquivos_imagem if not re.fullmatch(PADRAO_NOME_IMAGEM, item.name, re.IGNORECASE)]
    if invalidas:
        raise ValueError("Imagens com nomes inesperados: " + ", ".join(sorted(invalidas)))

    imagens = sorted(arquivos_imagem, key=numero_pagina)
    if not imagens:
        raise ValueError(f"Nenhuma imagem encontrada em {pasta}")
    if len(imagens) > MAXIMO_IMAGENS:
        raise ValueError(f"Máximo de {MAXIMO_IMAGENS} imagens excedido.")

    paginas = [numero_pagina(item) for item in imagens]
    esperadas = list(range(1, len(imagens) + 1))
    if paginas != esperadas:
        raise ValueError(f"Sequência de imagens inválida. Encontrado {paginas}; esperado {esperadas}.")
    return imagens


def linhas_da_pagina(pagina: int, numero_linhas: int = NUMERO_LINHAS) -> int:
    inicio = (pagina - 1) * numero_linhas
    restantes = CAPACIDADE_GUILDA - inicio
    return max(0, min(numero_linhas, restantes))


def caminhos_saida(output_dir: Path, raid_numero: int) -> dict[str, Path]:
    prefixo = f"raid_{raid_numero}"
    return {
        "bruto": output_dir / "csv" / f"{prefixo}_bruto.csv",
        "revisado": output_dir / "csv" / f"{prefixo}_revisado.csv",
        "json": output_dir / "json" / f"{prefixo}.json",
        "relatorio": output_dir / "json" / f"{prefixo}_relatorio.json",
        "revisao": output_dir / "revisao" / prefixo,   # recortes de nomes novos/ilegíveis
    }


def garantir_saida_livre(caminhos: dict[str, Path], force: bool) -> None:
    existentes = [
        str(caminho) for chave, caminho in caminhos.items()
        if chave != "revisao" and caminho.exists()
    ]
    if existentes and not force:
        raise FileExistsError(
            "A raid já possui arquivos processados. Use --force somente após conferir:\n- "
            + "\n- ".join(existentes)
        )


def salvar_relatorio(caminho: Path, relatorio: dict) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    args = parse_args()
    try:
        ended_at = validar_data(args.ended_at)
        imagens = listar_imagens(args.images_dir)
        saidas = caminhos_saida(args.output_dir, args.raid)
        garantir_saida_livre(saidas, args.force)
    except (ValueError, FileExistsError) as exc:
        print(f"[BLOQUEADO] {exc}")
        return 2

    correcoes = correcoes_da_raid(args.raid)
    if correcoes:
        print(f"Correções revisadas carregadas exclusivamente para a Raid {args.raid}: {len(correcoes)}")
    else:
        print(f"Nenhuma correção revisada cadastrada para a Raid {args.raid}.")

    # Elenco: NOMES_VALIDOS é a fonte da verdade. Antes de qualquer OCR, a lista
    # escrita à mão é conferida (nome repetido, vírgula faltando, acima da capacidade).
    erros_elenco = validar_elenco(NOMES_VALIDOS)
    if erros_elenco:
        print("[BLOQUEADO] NOMES_VALIDOS (src/config.py) tem problemas:")
        for erro in erros_elenco:
            print(f"  - {erro}")
        return 2

    contexto = construir_contexto(args.raid, dir_json=args.output_dir / "json")
    print(f"Elenco declarado em NOMES_VALIDOS: {len(contexto.roster_atual)} membro(s).")
    if contexto.fonte_elenco == "historico":
        print(f"Elenco anterior para comparação: Raid {contexto.raid_anterior} ({len(contexto.roster_anterior)} membros).")
    for aviso in contexto.avisos:
        print(f"[AVISO] {aviso}")

    if saidas["revisao"].exists() and args.force:
        for antigo in saidas["revisao"].glob("*.png"):
            antigo.unlink()

    todos_dados = []
    numero_linhas_pagina = numero_linhas_padrao_para_imagem(str(imagens[0])) if imagens else NUMERO_LINHAS
    for imagem in imagens:
        pagina = numero_pagina(imagem)
        dados = processar_imagem(
            str(imagem),
            numero_linhas=linhas_da_pagina(pagina, numero_linhas_pagina),
            resolver_nome=contexto.resolver_nome,
            pasta_revisao=saidas["revisao"],
        )
        todos_dados.extend(dados)
        print()

    if not todos_dados:
        print("Nenhum dado extraído das imagens.")
        return 2

    print("-" * 70)
    print("EXPORTAÇÃO BRUTA DO OCR")
    exportar_csv(todos_dados, nome_arquivo=saidas["bruto"].name, pasta_saida=str(saidas["bruto"].parent))

    print("-" * 70)
    print(f"REVISÃO VINCULADA À RAID {args.raid}")
    registros_revisados, correcoes_aplicadas = aplicar_correcoes_raid(todos_dados, args.raid)
    metadata = {
        "raidNumber": args.raid,
        "endedAt": ended_at,
        "source": args.source,
    }

    print("-" * 70)
    print("ELENCO (o que a automação reconheceu ao comparar NOMES_VALIDOS com a raid anterior)")
    analise = analisar_elenco(registros_revisados, contexto)
    imprimir_resumo(analise.elenco)

    dados_tratados = tratar_dados_ocr(analise.registros, metadata=metadata, roster=analise.roster, elenco=analise.elenco)
    erros = validar_dados_tratados(dados_tratados, roster=analise.roster)
    erros.extend(verificar_ordem_ranking(analise.registros))
    erros.extend(analise.erros)
    for imagem, linha in correcoes_nao_aplicadas(todos_dados, args.raid):
        erros.append(
            f"Correção cadastrada para ({imagem!r}, linha {linha}) não encontrou nenhuma linha lida na Raid {args.raid}. "
            "Confira o nome da imagem e o número da linha dentro dela."
        )

    exportar_csv(
        dados_tratados["membros"],
        nome_arquivo=saidas["revisado"].name,
        pasta_saida=str(saidas["revisado"].parent),
    )
    salvar_json(dados_tratados, saidas["json"])

    resumo = dados_tratados["resumo"]
    relatorio = {
        "raidNumber": args.raid,
        "endedAt": ended_at,
        "source": args.source,
        "status": "validada" if not erros else "revisao_pendente",
        "promovida": False,
        "imagens": [imagem.name for imagem in imagens],
        "linhasProcessadas": len(todos_dados),
        "participantes": resumo["participantes"],
        "ausentes": resumo["ausentes"],
        "danoTotal": resumo["dano_total_guilda"],
        "registrosCorrigidos": len(correcoes_aplicadas),
        "registrosPendentes": resumo["registros_revisar"],
        "duplicadosDetectados": resumo["duplicados_detectados"],
        "elenco": {
            "raidAnterior": analise.elenco["raidAnterior"],
            "fonteElenco": analise.elenco["fonteElenco"],
            "contagens": analise.elenco["contagens"],
            "saidos": [item["nome"] for item in analise.elenco["saidos"]],
            "novos": [item["nome"] for item in analise.elenco["novos"]],
            "retornantes": [item["nome"] for item in analise.elenco["retornantes"]],
            "ausentes": analise.elenco["ausentes"],
            "avisos": analise.elenco["avisos"],
        },
        "erros": erros,
        "correcoesAplicadas": correcoes_aplicadas,
    }
    salvar_relatorio(saidas["relatorio"], relatorio)

    print("-" * 70)
    print(f"Raid: {args.raid}")
    print(f"Encerramento: {ended_at}")
    print(f"Fonte: {args.source}")
    print(f"Participantes: {resumo['participantes']}")
    print(f"Ausentes: {resumo['ausentes']}")
    print(f"Dano total: {resumo['dano_total_guilda']}")
    print(f"Registros corrigidos: {len(correcoes_aplicadas)}")
    print(f"Registros pendentes: {resumo['registros_revisar']}")
    print(f"Membros no elenco: {resumo['membros_cadastrados']}")
    print(f"Status: {relatorio['status']}")
    print(f"JSON oficial: {saidas['json']}")

    if erros:
        for erro in erros:
            print(f"[ERRO] {erro}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
    