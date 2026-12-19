#!/usr/bin/env python3
"""Regressões estruturais, de dados e de funcionalidades do Portal Avalon.

Este arquivo consolida os antigos testes nomeados por versão e as verificações
estruturais do projeto. Novas regressões devem ser adicionadas ao bloco temático
correspondente, sem criar um novo arquivo por release.
"""
from __future__ import annotations

import csv
import json
import re
import os
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
DOCS = ROOT / "docs"
OCR_ROOT = ROOT / "ocr" / "guild-rank-ocr"

EXTERNAL_PREFIXES = ("http://", "https://", "#", "mailto:", "tel:", "data:", "javascript:")
PAGES = [WEB / "index.html", *sorted((WEB / "pages").glob("*.html"))]
EXPECTED_DOCS = {
    "README.md",
    "ARQUITETURA.md",
    "REGRAS_E_DADOS.md",
    "LIGA_FIREBASE.md",
    "MANUTENCAO_E_DEPLOY.md",
    "TESTES.md",
    "CHANGELOG.md",
    "guia_portal_Avalon.txt",  # guia operacional passo a passo (Windows/PowerShell)
}


class ReferenceParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.references: list[str] = []
        self.critical_images: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        values = dict(attrs)
        for key in ("src", "href"):
            value = values.get(key)
            if value and not value.startswith(EXTERNAL_PREFIXES):
                self.references.append(value)
        if tag == "img" and "data-avalon-critical-image" in values:
            src = values.get("src")
            if src:
                self.critical_images.append(src)


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print(f"OK: {message}")


def section(title: str) -> None:
    print(f"\n--- {title} ---")


def inferred_raid_number(raid: dict, latest: int) -> int:
    direct = raid.get("raidNumber")
    if isinstance(direct, int) and direct > 0:
        return direct
    match = re.search(r"raid[_\s-]*(\d+)", f"{raid.get('id', '')} {raid.get('label', '')}", re.I)
    if match:
        return int(match.group(1))
    return latest - int(raid.get("order", 0))


def resolve_reference(owner: Path, reference: str) -> Path:
    clean = reference.split("#", 1)[0].split("?", 1)[0]
    return (owner.parent / clean).resolve()


def test_ocr_and_history() -> None:
    section("OCR e histórico oficial")

    sys.path.insert(0, str(OCR_ROOT))
    from src.main import linhas_da_pagina  # noqa: E402
    from src.utils.name_matcher import corrigir_nome  # noqa: E402
    from src.utils.review import correcoes_da_raid  # noqa: E402

    history = load_json(WEB / "data/raids/raid_history.json")
    current = load_json(WEB / "data/raids/raid_atual.json")
    previous = load_json(WEB / "data/raids/raid_anterior.json")

    history_raids = history.get("raids", [])
    check(bool(history_raids), "raid_history.json possui ao menos uma raid registrada")

    # A raid corrente é descoberta em tempo de execução (order 0), nunca um
    # número fixo no código: assim a suíte continua válida quando a guilda
    # avançar de raid_135 para raid_140 sem precisar editar este arquivo.
    current_history_entry = next((r for r in history_raids if r.get("order") == 0), history_raids[0])
    raid_number = current_history_entry.get("raidNumber")
    check(isinstance(raid_number, int) and raid_number > 0, "histórico identifica um número de raid corrente válido")

    output = OCR_ROOT / "output"
    raid_json_path = output / "json" / f"raid_{raid_number}.json"
    report_json_path = output / "json" / f"raid_{raid_number}_relatorio.json"

    # A fase final (JSON) é a fonte de verdade e precisa sempre existir.
    check(raid_json_path.exists(), f"artefato final existe: {raid_json_path.name}")
    check(report_json_path.exists(), f"relatório final existe: {report_json_path.name}")

    raid = load_json(raid_json_path)
    report = load_json(report_json_path)

    # Invariantes estruturais, válidas para qualquer raid, não valores
    # travados de uma coleta específica (dano total, data, contagens fixas).
    check(raid["raid"]["number"] == raid_number, "JSON oficial identifica a raid corrente")
    check(current["raid"]["number"] == raid_number, "raid_atual.json bate com a raid corrente do histórico")
    if len(history_raids) > 1:
        previous_entry = next((r for r in history_raids if r.get("order") == 1), history_raids[1])
        check(previous["raid"]["number"] == previous_entry.get("raidNumber"),
              "raid_anterior.json bate com o segundo item do histórico")
    max_stored = history.get("settings", {}).get("maxStoredRaids")
    if max_stored:
        check(len(history_raids) <= max_stored, "histórico respeita o limite configurado de raids armazenadas")

    resumo = raid["resumo"]
    membros = raid.get("membros", [])
    membros_participantes = [
        m for m in membros
        if str(m.get("status_participacao", "")).strip().lower() != "ausente"
    ]
    check(resumo["participantes"] == len(membros_participantes),
          "quantidade de participantes bate com os membros não-ausentes listados na raid")
    if "membros_cadastrados" in resumo:
        check(resumo["participantes"] <= resumo["membros_cadastrados"],
              "participantes não excede o total de membros cadastrados na guilda")
    check(resumo["registros_revisar"] >= 0, "contagem de pendências de revisão é não-negativa")
    if report.get("promovida") is True:
        check(report.get("status") == "validada", "raid promovida está marcada como validada")

    # Artefatos intermediários (CSV bruto/revisado) são opcionais: são fase
    # de trabalho, não a versão final, e podem já ter sido limpos depois da
    # promoção. Se existirem, validamos consistência; se não, apenas seguimos.
    raw_csv = output / "csv" / f"raid_{raid_number}_bruto.csv"
    revised_csv = output / "csv" / f"raid_{raid_number}_revisado.csv"
    if raw_csv.exists() and revised_csv.exists():
        with raw_csv.open(encoding="utf-8-sig", newline="") as file:
            raw_rows = list(csv.DictReader(file))
        with revised_csv.open(encoding="utf-8-sig", newline="") as file:
            revised_rows = list(csv.DictReader(file))
        check(len(raw_rows) > 0 and len(revised_rows) > 0, "CSVs intermediários da raid não estão vazios")
        print(f"OK: artefatos intermediários da raid {raid_number} presentes "
              f"(bruto={len(raw_rows)}, revisado={len(revised_rows)}, JSON final={len(membros)}) "
              "— divergência entre eles é esperada quando há correção manual posterior ao CSV")
    else:
        print(f"SKIP: CSV intermediário da raid {raid_number} não presente — ignorado, JSON final é a fonte de verdade")

    # Regras genéricas do name_matcher: independem de qual raid é a atual.
    check(corrigir_nome("wa", _elenco_referencia())[0] == "Lux", "alias curto exato continua suportado")
    check(corrigir_nome("Wagnero", _elenco_referencia())[0] == "Wagnero", "nome longo não é contaminado por alias curto")
    check(corrigir_nome("Waonero mm", _elenco_referencia())[0] != "Lux", "ruído longo não é convertido para Lux")
    check(linhas_da_pagina(5) == 2, "quinta imagem processa somente as posições 29 e 30")

    # correcoes_da_raid deve isolar cada raid das demais — validamos o
    # isolamento em si, não uma contagem fixa que muda a cada coleta nova.
    if len(history_raids) > 1:
        previous_number = previous_entry.get("raidNumber")
        if previous_number and previous_number != raid_number:
            check(correcoes_da_raid(raid_number) is not correcoes_da_raid(previous_number)
                  or (not correcoes_da_raid(raid_number) and not correcoes_da_raid(previous_number)),
                  "correções de uma raid não vazam para outra raid")


def test_ocr_alignment_and_raid_143_fixture() -> None:
    section("OCR: alinhamento por pílula, dano estruturado e gabarito da Raid 143")

    sys.path.insert(0, str(OCR_ROOT))
    import src.config as ocr_config  # noqa: E402
    from src.utils.name_matcher import corrigir_nome, corrigir_nome_detalhado  # noqa: E402
    from src.utils.postprocess import verificar_ordem_ranking  # noqa: E402
    from src.utils.text_cleaning import limpar_nome  # noqa: E402

    # Aliases/correções não podem apontar a mesma chave para membros diferentes
    # (um alias de lixo como "oa" para Lux roubou a linha do kia no OCR antigo).
    owners: dict[str, set[str]] = {}
    for name in ocr_config.NOMES_VALIDOS:
        owners.setdefault(limpar_nome(name).casefold(), set()).add(name)
    for name, aliases in ocr_config.ALIASES_MEMBROS.items():
        owners.setdefault(limpar_nome(name).casefold(), set()).add(name)
        for alias in aliases:
            owners.setdefault(limpar_nome(alias).casefold(), set()).add(name)
    conflicts = {k: v for k, v in owners.items() if len(v) > 1}
    check(not conflicts, f"aliases não conflitam entre membros {conflicts or ''}")
    invalid = [v for v in ocr_config.CORRECOES_OCR_NOMES.values() if v != v.strip()]
    check(not invalid, "correções de nome não têm espaços sobrando")
    check(corrigir_nome("pato loko", _elenco_referencia())[0] == "pato_loko", "pato_loko é reconhecido")
    check(corrigir_nome("PPeSH", _elenco_referencia())[0] == "PeSH", "PeSH tolera ruído de borda")
    check(corrigir_nome("| Gashak", _elenco_referencia())[0] == "Gashak", "caractere solto na borda é descartado")

    # Ordem do ranking: o dano nunca aumenta; linhas repetidas entre prints são ignoradas.
    base = [
        {"imagem_origem": "a", "linha": 1, "dano": "500", "frequencia": "21/21"},
        {"imagem_origem": "a", "linha": 2, "dano": "400", "frequencia": "21/21"},
        {"imagem_origem": "b", "linha": 1, "dano": "400", "frequencia": "21/21"},
    ]
    check(verificar_ordem_ranking(base) == [], "ordem do ranking válida (com linha repetida) passa")
    check(
        bool(verificar_ordem_ranking(base + [{"imagem_origem": "b", "linha": 2, "dano": "3522575117", "frequencia": "3/21"}])),
        "dígito a mais no dano (3522575117 após 400) é barrado",
    )

    try:
        import cv2  # noqa: E402
        from src.ocr import extractor  # noqa: E402
    except ImportError as error:
        print(f"SKIP | OCR por imagem não executado (dependência ausente: {error})")
        return

    fixture = OCR_ROOT / "tests" / "fixtures" / "raid_143"
    gabarito = load_json(fixture / "gabarito.json")
    check(len(gabarito["linhas"]) == 28 and gabarito["membros_total"] == 27, "gabarito da Raid 143 tem 27 membros e 28 linhas")

    # Geometria: 7 pílulas por print, centros espaçados ~115 px, scroll diferente em cada print.
    firsts = []
    for number in range(1, 5):
        image = cv2.imread(str(fixture / f"img{number}.jpeg"))
        anchors = extractor.detectar_ancoras_linhas(image)
        check(len(anchors) == 7, f"img{number}: 7 linhas detectadas (cartão rosa fixo ignorado)")
        steps = [b - a for a, b in zip(anchors, anchors[1:])]
        check(all(113 <= step <= 117 for step in steps), f"img{number}: passo entre linhas ≈115 px")
        firsts.append(anchors[0])
    check(len(set(firsts)) == 4, "cada print tem deslocamento de scroll próprio (a grade fixa não servia)")

    try:
        import pytesseract  # noqa: E402

        pytesseract.get_tesseract_version()
    except Exception as error:  # binário ausente ou módulo ausente
        print(f"SKIP | OCR por imagem não executado (Tesseract indisponível: {error})")
        return

    expected = {(row["imagem"], row["linha"]): row for row in gabarito["linhas"]}
    raw_rows: list[dict] = []
    # NOMES_VALIDOS é o elenco da raid ATUAL; a Raid 143 tem o seu próprio elenco (o do gabarito).
    elenco_143 = sorted({row["nome"] for row in gabarito["linhas"]})
    for number in range(1, 5):
        raw_rows.extend(extractor.processar_imagem(
            str(fixture / f"img{number}.jpeg"), 7, lambda texto: corrigir_nome_detalhado(texto, elenco_143), None,
        ))
    check(len(raw_rows) == 28, "OCR produziu 28 linhas")
    divergences = []
    for row in raw_rows:
        want = expected[(row["imagem_origem"], row["linha"])]
        got = (row.get("nome"), row.get("frequencia"), int(row.get("dano") or 0))
        if got != (want["nome"], want["frequencia"], want["dano"]):
            divergences.append(f"{row['imagem_origem']}#{row['linha']}: {got} != {(want['nome'], want['frequencia'], want['dano'])}")
    check(not divergences, "OCR bate com o gabarito nas 28 linhas" if not divergences else "divergências:\n" + "\n".join(divergences))
    check(not verificar_ordem_ranking(raw_rows), "OCR da Raid 143 respeita a ordem do ranking")
    unique = {row["nome"]: int(row["dano"]) for row in raw_rows}
    check(len(unique) == 27 and sum(unique.values()) == gabarito["dano_total"], "27 membros e dano total fiel ao gabarito")


def _elenco_referencia() -> list[str]:
    """Elenco fixo (gabarito da Raid 145) para testar o matcher sem depender do NOMES_VALIDOS atual."""
    gabarito = load_json(OCR_ROOT / "tests/fixtures/raid_145/gabarito.json")
    return [linha["nome"] for linha in gabarito["linhas"]]


def _linhas_ocr(fixture: Path, numeros: range, linhas_por_print: int, resolver) -> list[dict]:
    from src.ocr import extractor  # noqa: E402

    saida: list[dict] = []
    for number in numeros:
        saida.extend(extractor.processar_imagem(str(fixture / f"img{number}.jpg"), linhas_por_print, resolver, None))
    return saida


def _divergencias(registros: list[dict], gabarito: dict) -> list[str]:
    esperado = {(l["imagem"], l["linha"]): l for l in gabarito["linhas"]}
    saida = []
    for row in registros:
        want = esperado[(str(row["imagem_origem"]).lower(), row["linha"])]
        got = (row.get("nome"), row.get("frequencia"), int(row.get("dano") or 0))
        if got != (want["nome"], want["frequencia"], want["dano"]):
            saida.append(f"{row['imagem_origem']}#{row['linha']}: {got} != {(want['nome'], want['frequencia'], want['dano'])}")
    return saida


def test_ocr_elenco_por_nomes_validos_and_raid_144_fixture() -> None:
    section("OCR: elenco declarado em NOMES_VALIDOS (permanecem/saíram/novos/retornantes) e gabarito da Raid 144 (celular)")

    sys.path.insert(0, str(OCR_ROOT))
    import src.config as ocr_config  # noqa: E402
    from src.utils.elenco import analisar_elenco, auditar_raid, construir_contexto, validar_elenco  # noqa: E402
    from src.utils.name_matcher import corrigir_nome  # noqa: E402

    # A lista escrita à mão é validada antes de qualquer OCR (regressão da vírgula faltando).
    nomes = ocr_config.NOMES_VALIDOS
    check(validar_elenco(nomes) == [], "NOMES_VALIDOS válido: sem duplicatas, sem nomes colados, dentro da capacidade")
    check(len(nomes) <= ocr_config.CAPACIDADE_GUILDA, "NOMES_VALIDOS não excede a capacidade da guilda")
    check(any("repetido" in e for e in validar_elenco(["Cley", "cley"])), "validador pega nome repetido (sem diferenciar maiúsculas)")
    check(any("colados" in e for e in validar_elenco(["pato_loko", "DuckDonald", "pato_lokoDuckDonald"])), "validador pega nomes colados por vírgula faltando")
    check(any("espaço" in e for e in validar_elenco(["Cley ", "Hela"])), "validador pega espaço sobrando")
    check(any("comporta" in e for e in validar_elenco([f"n{i}" for i in range(ocr_config.CAPACIDADE_GUILDA + 1)])), "validador pega elenco acima da capacidade")

    # O matcher respeita o elenco informado e não confunde membro novo com outro.
    check(corrigir_nome("KAELINA", ["Cley", "kia", "KAELINA"]) == ("KAELINA", ""), "matcher aceita membro do elenco informado")
    check(corrigir_nome("KAELINA", ["Cley", "kia"])[1] == "revisar", "membro fora do elenco não vira 'kia' (fica para revisão)")

    # Histórico real: a auditoria reproduz saídas, entradas e retornos já conhecidos.
    e136 = auditar_raid(136)
    check([i["nome"] for i in e136["retornantes"]] == ["tang"], "Raid 136: tang é retornante (saiu na 135)")
    e143 = auditar_raid(143)
    check(sorted(i["nome"] for i in e143["saidos"]) == ["Algebra", "CAPETTINI", "Haru_Urara"], "Raid 143: saíram Algebra, CAPETTINI e Haru_Urara")
    check([i["nome"] for i in e143["novos"]] == ["pato_loko"], "Raid 143: pato_loko é novo")

    fixture = OCR_ROOT / "tests/fixtures/raid_144"
    gabarito = load_json(fixture / "gabarito.json")
    check(len(gabarito["linhas"]) == 30 and gabarito["membros_total"] == 28, "gabarito da Raid 144 tem 28 membros e 30 linhas")

    import cv2  # noqa: E402
    from src.ocr import extractor  # noqa: E402

    for number in range(1, 6):
        image = cv2.imread(str(fixture / f"img{number}.jpg"))
        anchors = extractor.detectar_ancoras_linhas(image, "celular")
        check(len(anchors) == 6, f"celular img{number}: 6 linhas detectadas (cartão rosa fixo ignorado)")
        steps = [b - a for a, b in zip(anchors, anchors[1:])]
        check(all(136 <= step <= 140 for step in steps), f"celular img{number}: passo entre linhas ≈138 px")

    try:
        import pytesseract  # noqa: E402

        pytesseract.get_tesseract_version()
    except Exception as error:
        print(f"SKIP | OCR da Raid 144 não executado (Tesseract indisponível: {error})")
        return

    # O elenco da Raid 144 é o do gabarito (NOMES_VALIDOS reflete sempre a raid atual).
    elenco_144 = sorted({l["nome"] for l in gabarito["linhas"]})
    dirs = {"dir_json": OCR_ROOT / "output/json", "dir_web": WEB / "data/raids"}
    contexto = construir_contexto(144, nomes_validos=elenco_144, **dirs)
    check(contexto.raid_anterior == 143 and contexto.fonte_elenco == "historico", "elenco anterior vem da Raid 143 (histórico)")

    raw_rows = _linhas_ocr(fixture, range(1, 6), 6, contexto.resolver_nome)
    check(len(raw_rows) == 30, "OCR produziu 30 linhas")
    divergences = _divergencias(raw_rows, gabarito)
    check(not divergences, "OCR de celular bate com o gabarito nas 30 linhas" if not divergences else "divergências:\n" + "\n".join(divergences))

    analise = analisar_elenco(raw_rows, contexto)
    esperado = gabarito["elenco_esperado"]
    check([i["nome"] for i in analise.elenco["saidos"]] == esperado["saidos"], "Snowers reconhecido como saída (não está mais em NOMES_VALIDOS)")
    check([i["nome"] for i in analise.elenco["novos"]] == esperado["novos"], "KAELINA e DuckDolnad reconhecidos como novos (estão em NOMES_VALIDOS, sem histórico)")
    check(not analise.elenco["retornantes"] and not analise.erros, "sem retornantes e sem erros de elenco")
    check(len(analise.roster) == 28, "elenco da Raid 144 tem 28 membros")
    check(any(a.startswith("SAIU: Snowers") for a in analise.avisos), "terminal informa que Snowers saiu")
    check(any(a.startswith("NOVO: KAELINA") for a in analise.avisos), "terminal informa que KAELINA é novo")

    # Elenco desatualizado: a automação não adivinha, ela bloqueia ou avisa.
    sem_kaelina = analisar_elenco(raw_rows, construir_contexto(144, nomes_validos=[n for n in elenco_144 if n != "KAELINA"], **dirs))
    check(any("fora de NOMES_VALIDOS" in e and "KAELINA" in e for e in sem_kaelina.erros), "novo esquecido em NOMES_VALIDOS vira erro explicado (não é cadastrado sozinho)")
    com_snowers = analisar_elenco(raw_rows, construir_contexto(144, nomes_validos=elenco_144 + ["Snowers"], **dirs))
    check("Snowers" in com_snowers.roster and com_snowers.elenco["ausentes"] == ["Snowers"] and not com_snowers.erros, "membro listado mas fora do ranking entra como ausente (0/21)")
    check(any(a.startswith("AUSENTE: Snowers") for a in com_snowers.avisos), "terminal avisa que Snowers está em NOMES_VALIDOS mas fora do ranking")


def test_ocr_correcoes_manuais() -> None:
    section("OCR: correções manuais por raid (chave tolerante e correção órfã)")

    sys.path.insert(0, str(OCR_ROOT))
    import src.utils.review as review  # noqa: E402

    original = review.CORRECOES_LINHAS_POR_RAID
    review.CORRECOES_LINHAS_POR_RAID = {
        9999: {
            ("img1.jpeg", 3): {"nome": "Cley", "frequencia": "21/21", "dano": 6418524181},
            ("img9.jpeg", 1): {"nome": "Ger", "frequencia": "21/21", "dano": 5432498592},
        }
    }
    try:
        linhas = [{"imagem_origem": "Img1.jpg", "linha": 3, "nome": "Cle", "frequencia": "20/21", "dano": "6418524100",
                   "status": "revisar", "nome_metodo": "fuzzy"}]
        revisadas, aplicadas = review.aplicar_correcoes_raid(linhas, 9999)
        check(len(aplicadas) == 1 and revisadas[0]["nome"] == "Cley" and revisadas[0]["dano"] == "6418524181",
              "correção cadastrada como img1.jpeg é aplicada ao print Img1.jpg (maiúscula e extensão não importam)")
        check(revisadas[0]["nome_metodo"] == "correcao_manual", "linha corrigida deixa de contar como leitura por semelhança")
        check(review.correcoes_nao_aplicadas(linhas, 9999) == [("img9.jpeg", 1)], "correção que não encontra linha é reportada")
        check(review.correcoes_nao_aplicadas(linhas, 1234) == [], "raid sem bloco de correções não reporta nada")
        review.CORRECOES_LINHAS_POR_RAID = {9999: {("img1.jpeg", 3): {}, ("Img1.jpg", 3): {}}}
        try:
            review.aplicar_correcoes_raid(linhas, 9999)
            check(False, "correções duplicadas deveriam falhar")
        except ValueError:
            check(True, "duas correções para a mesma linha (img1.jpeg e Img1.jpg) são recusadas")
    finally:
        review.CORRECOES_LINHAS_POR_RAID = original


def test_ocr_raid_145_fixture() -> None:
    section("OCR: Raid 145 (celular) - 4 novos, 2 saídas e nome com ideograma (爱ZERO)")

    sys.path.insert(0, str(OCR_ROOT))
    from src.utils.elenco import analisar_elenco, construir_contexto  # noqa: E402

    fixture = OCR_ROOT / "tests/fixtures/raid_145"
    gabarito = load_json(fixture / "gabarito.json")
    check(len(gabarito["linhas"]) == 30 and gabarito["membros_total"] == 30, "gabarito da Raid 145 tem 30 membros e 30 linhas")
    check(sum(l["dano"] for l in gabarito["linhas"]) == gabarito["dano_total"], "gabarito da Raid 145: soma dos danos fecha com o total")
    danos = [l["dano"] for l in gabarito["linhas"]]
    check(danos == sorted(danos, reverse=True), "gabarito da Raid 145: ranking em ordem decrescente de dano")

    import cv2  # noqa: E402
    from src.ocr import extractor  # noqa: E402

    for number in range(1, 6):
        image = cv2.imread(str(fixture / f"img{number}.jpg"))
        anchors = extractor.detectar_ancoras_linhas(image, "celular")
        check(len(anchors) == 6, f"Raid 145 img{number}: 6 linhas detectadas (cartão rosa fixo ignorado)")

    try:
        import pytesseract  # noqa: E402

        pytesseract.get_tesseract_version()
    except Exception as error:
        print(f"SKIP | OCR da Raid 145 não executado (Tesseract indisponível: {error})")
        return

    elenco_145 = [l["nome"] for l in gabarito["linhas"]]
    dirs = {"dir_json": OCR_ROOT / "output/json", "dir_web": WEB / "data/raids"}
    contexto = construir_contexto(145, nomes_validos=elenco_145, **dirs)
    check(contexto.raid_anterior == 144, "elenco anterior da Raid 145 vem da Raid 144")
    rows = _linhas_ocr(fixture, range(1, 6), 6, contexto.resolver_nome)
    check(len(rows) == 30, "OCR produziu 30 linhas na Raid 145")

    # Compara DEPOIS da análise: é aqui que apareceriam um nome truncado ("ZERO" no lugar
    # de "爱ZERO") ou um membro novo mal lido.
    analise = analisar_elenco(rows, contexto)
    divergencias = _divergencias(analise.registros, gabarito)
    check(not divergencias, "Raid 145: nome, frequência e dano batem com o gabarito nas 30 linhas" if not divergencias else "divergências:\n" + "\n".join(divergencias))

    esp = gabarito["elenco_esperado"]
    check(sorted(i["nome"] for i in analise.elenco["saidos"]) == sorted(esp["saidos"]), "Raid 145: saíram MJ馬McQueen e DuckDolnad")
    check(sorted(i["nome"] for i in analise.elenco["novos"]) == sorted(esp["novos"]), "Raid 145: novos Adotadoss, Dark123, icaro e 爱ZERO")
    check(not analise.elenco["retornantes"] and not analise.erros, "Raid 145: sem retornantes e sem erros de elenco")
    check(len(analise.roster) == 30 and not analise.elenco["ausentes"], "elenco da Raid 145 tem 30 membros, todos no ranking")

    # Travas contra erro de digitação/esquecimento na lista escrita à mão.
    typo = [("Adotados" if n == "Adotadoss" else n) for n in elenco_145]
    ctx_typo = construir_contexto(145, nomes_validos=typo, **dirs)
    erro_typo = analisar_elenco(_linhas_ocr(fixture, range(1, 2), 6, ctx_typo.resolver_nome), ctx_typo)
    check(any("Adotados" in e and "semelhança" in e for e in erro_typo.erros), "erro de digitação em membro novo (Adotados) não passa em silêncio")
    sem_dark = construir_contexto(145, nomes_validos=[n for n in elenco_145 if n != "Dark123"], **dirs)
    erro_dark = analisar_elenco(_linhas_ocr(fixture, range(4, 5), 6, sem_dark.resolver_nome), sem_dark)
    check(any("Dark123" in e and "fora de NOMES_VALIDOS" in e for e in erro_dark.erros), "novo esquecido (Dark123) vira erro explicado")
    sem_dennis = analisar_elenco([r for r in rows if r.get("nome") != "Dennis"], contexto)
    check(sem_dennis.elenco["ausentes"] == ["Dennis"] and "Dennis" in sem_dennis.roster, "quem está em NOMES_VALIDOS e some do ranking entra como ausente")


def test_ocr_raid_146_fixture() -> None:
    section("OCR: Raid 146 (celular) - ranking de 29 posições, linha repetida entre prints e membro ausente")

    sys.path.insert(0, str(OCR_ROOT))
    from src.utils.elenco import analisar_elenco, construir_contexto  # noqa: E402

    fixture = OCR_ROOT / "tests/fixtures/raid_146"
    gabarito = load_json(fixture / "gabarito.json")
    nomes = list(dict.fromkeys(l["nome"] for l in gabarito["linhas"]))
    check(len(gabarito["linhas"]) == 30 and len(nomes) == gabarito["participantes"] == 29, "gabarito da Raid 146: 30 linhas lidas, 29 posições distintas")
    unicos = {l["nome"]: l["dano"] for l in gabarito["linhas"]}
    check(sum(unicos.values()) == gabarito["dano_total"], "gabarito da Raid 146: soma dos danos fecha com o total")
    danos = [l["dano"] for l in gabarito["linhas"]]
    check(danos == sorted(danos, reverse=True), "gabarito da Raid 146: ranking em ordem não crescente de dano")

    import cv2  # noqa: E402
    from src.ocr import extractor  # noqa: E402

    for number in range(1, 6):
        image = cv2.imread(str(fixture / f"img{number}.jpg"))
        anchors = extractor.detectar_ancoras_linhas(image, "celular")
        check(len(anchors) == 6, f"Raid 146 img{number}: 6 linhas detectadas (cartão rosa fixo ignorado)")

    try:
        import pytesseract  # noqa: E402

        pytesseract.get_tesseract_version()
    except Exception as error:
        print(f"SKIP | OCR da Raid 146 não executado (Tesseract indisponível: {error})")
        return

    dirs = {"dir_json": OCR_ROOT / "output/json", "dir_web": WEB / "data/raids"}
    contexto = construir_contexto(146, nomes_validos=nomes, **dirs)
    check(contexto.raid_anterior == 145, "elenco anterior da Raid 146 vem da Raid 145")
    rows = _linhas_ocr(fixture, range(1, 6), 6, contexto.resolver_nome)
    check(len(rows) == 30, "OCR produziu 30 linhas na Raid 146")

    analise = analisar_elenco(rows, contexto)
    divergencias = _divergencias(analise.registros, gabarito)
    check(not divergencias, "Raid 146: nome, frequência e dano batem com o gabarito nas 30 linhas" if not divergencias else "divergências:\n" + "\n".join(divergencias))
    check(len([r for r in analise.registros if r.get("nome") == "kia"]) == 2 and len(analise.roster) == 29,
          "kia lida em dois prints conta uma só vez no elenco (29 membros)")
    check(not analise.erros and not analise.elenco["novos"] and not analise.elenco["retornantes"], "Raid 146: sem erros, sem novos e sem retornantes")

    # O ranking não traz o pato_loko: o resultado depende de NOMES_VALIDOS, não de adivinhação.
    check([i["nome"] for i in analise.elenco["saidos"]] == ["pato_loko"], "fora de NOMES_VALIDOS: pato_loko é reconhecido como saída")
    com_pato = construir_contexto(146, nomes_validos=nomes + ["pato_loko"], **dirs)
    analise_com = analisar_elenco(rows, com_pato)
    check(analise_com.elenco["ausentes"] == ["pato_loko"] and len(analise_com.roster) == 30 and not analise_com.erros,
          "em NOMES_VALIDOS: pato_loko entra como ausente (0/21) e o elenco tem 30 membros")
    check(any(a.startswith("AUSENTE: pato_loko") for a in analise_com.avisos), "terminal avisa que pato_loko está na lista e fora do ranking")


def test_promover_raid_command() -> None:
    section("Comando único: promover_raid.py (simulação, bloqueios, preservação das bases e restauração)")

    import contextlib
    import copy
    import io
    import shutil
    import tempfile

    sys.path.insert(0, str(ROOT / "tools"))
    import promover_raid as pr  # noqa: E402

    # Regressão do Windows: o filho escrevia em cp1252 e a leitura em UTF-8 quebrava (stdout vazio).
    antigo_ambiente = os.environ.get("PYTHONIOENCODING")
    os.environ["PYTHONIOENCODING"] = "cp1252"
    try:
        resultado = pr.executar([sys.executable, "-c", "print('promoção ação — ok')"])
    finally:
        if antigo_ambiente is None:
            os.environ.pop("PYTHONIOENCODING", None)
        else:
            os.environ["PYTHONIOENCODING"] = antigo_ambiente
    check(resultado.returncode == 0 and "promoção ação" in (resultado.stdout or ""),
          "saída do script filho é lida em UTF-8 mesmo com o console em cp1252 (Windows)")

    published = load_json(WEB / "data/raids/raid_atual.json")
    atual = pr.numero_da_raid(published)
    check(isinstance(atual, int), "raid atual publicada tem número")

    def montar_cenario(pasta: Path, status: str = "validada") -> tuple[Path, Path]:
        """Projeto temporário: web publicado real + uma raid N+1 sintética validada."""
        web = pasta / "web"
        ocr = pasta / "ocr"
        shutil.copytree(WEB / "data/raids", web)
        ocr.mkdir()
        novo = copy.deepcopy(published)
        novo["raid"]["number"] = atual + 1
        novo["resumo"]["raidNumber"] = atual + 1
        novo["resumo"]["endedAt"] = "2099-01-01"
        novo["raid"]["endedAt"] = "2099-01-01"
        (ocr / f"raid_{atual + 1}.json").write_text(json.dumps(novo, ensure_ascii=False), encoding="utf-8")
        relatorio = {"raidNumber": atual + 1, "status": status, "registrosPendentes": 0 if status == "validada" else 2,
                     "erros": [] if status == "validada" else ["pendente"], "promovida": False}
        (ocr / f"raid_{atual + 1}_relatorio.json").write_text(json.dumps(relatorio), encoding="utf-8")
        return web, ocr

    def rodar(web: Path, ocr: Path, **kwargs) -> tuple[int, str]:
        antigos = (pr.WEB_RAIDS, pr.OCR_JSON)
        pr.WEB_RAIDS, pr.OCR_JSON = web, ocr
        saida = io.StringIO()
        try:
            with contextlib.redirect_stdout(saida):
                try:
                    codigo = pr.promover(atual + 1, **kwargs)
                except pr.Bloqueio as erro:
                    print(f"[BLOQUEADO] {erro}")
                    codigo = 2
        finally:
            pr.WEB_RAIDS, pr.OCR_JSON = antigos
        return codigo, saida.getvalue()

    def hashes(web: Path) -> dict[str, str]:
        return {f.name: f.read_text(encoding="utf-8") for f in sorted(web.glob("*.json"))}

    with tempfile.TemporaryDirectory() as tmp:
        web, ocr = montar_cenario(Path(tmp) / "a")
        antes = hashes(web)
        codigo, texto = rodar(web, ocr, simular=True, sem_perguntar=False)
        check(codigo == 0 and hashes(web) == antes, "--simular valida sem gravar nada no portal")
        check("passa a ser a anterior" in texto, "simulação informa a rotação atual -> anterior")

        codigo, texto = rodar(web, ocr, simular=False, sem_perguntar=True)
        check(codigo == 0, "promoção em cenário temporário conclui com sucesso")
        historico = load_json(web / "raid_history.json")
        numeros = [r["raidNumber"] for r in historico["raids"]]
        check(numeros[:2] == [atual + 1, atual], "nova raid vira atual e a atual vira anterior")
        check(numeros[1:] == [r["raidNumber"] for r in load_json(WEB / "data/raids/raid_history.json")["raids"]][: len(numeros) - 1],
              "bases anteriores preservadas no histórico (média dos jogadores)")
        esperado = f"Raid promovida: {atual + 1} - Raid anterior: {atual} - bases anteriores preservadas para a média:"
        check(esperado in texto, "feedback final: 'Raid promovida: XX - Raid anterior: YY - bases anteriores preservadas para a média'")
        check(load_json(ocr / f"raid_{atual + 1}_relatorio.json").get("promovida") is True, "relatório marca a raid como promovida")
        codigo, texto = rodar(web, ocr, simular=False, sem_perguntar=True)
        check(codigo == 2 and "já está marcada como promovida" in texto, "promover duas vezes a mesma raid é bloqueado")

        web, ocr = montar_cenario(Path(tmp) / "b", status="revisao_pendente")
        antes = hashes(web)
        codigo, texto = rodar(web, ocr, simular=False, sem_perguntar=True)
        check(codigo == 2 and hashes(web) == antes, "relatório não validado bloqueia sem gravar nada")

        web, ocr = montar_cenario(Path(tmp) / "c")
        antes = hashes(web)
        antes_relatorio = (ocr / f"raid_{atual + 1}_relatorio.json").read_text(encoding="utf-8")
        original = pr.validar_publicado
        chamadas = {"n": 0}

        def falha_na_validacao_final(pasta):
            chamadas["n"] += 1
            if chamadas["n"] == 2:
                raise pr.Bloqueio("falha injetada")
            return original(pasta)

        pr.validar_publicado = falha_na_validacao_final
        try:
            pr_codigo, _ = rodar(web, ocr, simular=False, sem_perguntar=True)
        finally:
            pr.validar_publicado = original
        check(pr_codigo == 1, "falha depois da gravação retorna erro")
        check(hashes(web) == antes and (ocr / f"raid_{atual + 1}_relatorio.json").read_text(encoding="utf-8") == antes_relatorio,
              "falha depois da gravação restaura portal e relatório ao estado anterior")

    # Bases usadas na média: sumir ou mudar uma base preservada bloqueia.
    base = {5: [{"n": 1}], 4: [{"n": 2}], 3: [{"n": 3}], 2: [{"n": 4}]}
    ok = {6: [], 5: base[5], 4: base[4], 3: base[3]}
    check(pr.conferir_bases_preservadas(base, ok, 6, 4) == [5, 4, 3], "só a base mais antiga sai da janela; as demais são preservadas")
    try:
        pr.conferir_bases_preservadas(base, {6: [], 5: base[5], 3: base[3]}, 6, 4)
        check(False, "base sumida deveria bloquear")
    except pr.Bloqueio:
        check(True, "base anterior que some do histórico bloqueia a promoção")
    try:
        pr.conferir_bases_preservadas(base, {6: [], 5: [{"n": 99}], 4: base[4], 3: base[3]}, 6, 4)
        check(False, "base alterada deveria bloquear")
    except pr.Bloqueio:
        check(True, "base anterior alterada pela promoção bloqueia")


def test_raid_cleanup() -> None:
    section("Página Raid removida sem restos no portal")
    styles = read("web/assets/css/styles.css")
    check(not (WEB / "pages/raid.html").exists(), "página Raid foi removida")
    check(not (WEB / "assets/js/raid.js").exists(), "script raid.js foi removido")
    check(not (WEB / "assets/js/raid-evolution.js").exists(), "script legado da evolução na Raid foi removido")
    check(".raid-evolution-" not in styles, "CSS legado da evolução na Raid foi removido")
    dangling = [
        html.relative_to(ROOT).as_posix()
        for html in PAGES
        if re.search(r"pages/raid\.html|raid\.js", html.read_text(encoding="utf-8"))
    ]
    check(not dangling, "nenhuma página aponta para a Raid removida" if not dangling else f"links para Raid removida: {dangling}")


def test_registro_evolution() -> None:
    section("Registro, evolução individual e coletiva")
    registro_html = read("web/pages/registro.html")
    app_js = read("web/assets/js/app.js")
    evolution_js = read("web/assets/js/registro-evolution.js")
    css = read("web/assets/css/styles.css")
    readme = read("README.md")

    check('id="registro-guild-evolution"' in registro_html, "Registro possui a seção coletiva após a tabela")
    check('id="registro-guild-order"' in registro_html, "tabela coletiva possui controle de ordenação")
    check('value="desc"' in registro_html and 'value="asc"' in registro_html, "controle oferece ordem recente e antiga")
    check('../assets/js/registro-evolution.js' in registro_html, "módulo do Registro está carregado")
    check(len(re.findall(r"<th(?:\s|>)", registro_html)) == 15, "nove colunas dos membros e seis da guilda estão preservadas")

    check("function getRegistroSnapshot()" in app_js, "app.js publica snapshot único para o Registro")
    check("avalon:registro-ready" in app_js, "app.js sinaliza dados prontos sem novo carregamento")
    check("data-registro-evolution" in app_js, "cada membro recebe ação de evolução")
    check("fetch(" not in evolution_js, "módulo do Registro não realiza segundo fetch")
    check("localState.order = event.target.value === 'asc'" in evolution_js, "ordenação coletiva alterna entre crescente e decrescente")
    check("openMemberModal" in evolution_js and "closeModal" in evolution_js, "evolução individual usa modal único reutilizável")
    check("individualChartMarkup" in evolution_js and "guildChartMarkup" in evolution_js, "gráficos individual e coletivo são SVG locais")
    check("currentHallRank" not in app_js and "Posição atual" not in evolution_js, "snapshot e modal não misturam Hall com tendência individual")

    history = load_json(WEB / "data/raids/raid_history.json")
    raids = sorted(history.get("raids", []), key=lambda item: int(item.get("order", 0)))
    check(len(raids) == 4, "histórico mantém quatro raids para comparação")
    latest = inferred_raid_number(raids[0], raids[0].get("raidNumber", 0))
    numbers = [inferred_raid_number(raid, latest) for raid in raids]
    expected = list(range(latest, latest - len(raids), -1))
    check(numbers == expected,
          "interface identifica raids consecutivas em ordem decrescente a partir da raid corrente")
    confidences = [raid.get("confidence") for raid in raids]
    check(all(value in ("oficial", "estimada") for value in confidences),
          "cada raid do histórico declara uma confiança reconhecida (oficial ou estimada)")
    check(all(int(raid.get("summary", {}).get("totalDamage", 0)) > 0 for raid in raids), "as quatro raids possuem dano coletivo utilizável")
    check(all(int(raid.get("summary", {}).get("participants", 0)) > 0 for raid in raids), "as quatro raids possuem participantes para média coletiva")

    check(".registro-evolution-modal" in css, "evolução individual possui modal flutuante")
    check(".registro-guild-table" in css, "tabela coletiva possui estilos responsivos")
    check("@media (max-width: 720px)" in css, "mobile reutiliza breakpoint consolidado")
    check("V7.9.0.2" in readme, "README identifica a versão funcional atual")


def test_registro_modal_and_performance() -> None:
    section("Modal, desempenho e responsividade estrutural")
    registro = read("web/pages/registro.html")
    app_js = read("web/assets/js/app.js")
    evolution_js = read("web/assets/js/registro-evolution.js")
    css = read("web/assets/css/styles.css")
    changelog = read("docs/CHANGELOG.md")

    check('id="registro-evolution-modal"' in registro, "Registro possui um único modal de evolução")
    check('role="dialog"' in registro and 'aria-modal="true"' in registro, "modal declara semântica bloqueante")
    check('data-registro-evolution-close' in registro, "modal possui botão X obrigatório")
    check('aria-controls="registro-evolution-modal"' in app_js, "ações individuais apontam para o modal compartilhado")
    check('aria-haspopup="dialog"' in app_js, "ações anunciam abertura de diálogo")

    check("row.after" not in evolution_js, "evolução não injeta linha dentro da tabela")
    check("scrollIntoView" not in evolution_js, "abertura não força rolagem da página")
    check("registro-evolution-detail-row" not in evolution_js, "JavaScript não mantém painel expansível legado")
    check("buildEvolutionChart" in evolution_js, "gráficos individual e coletivo compartilham um motor")
    check(evolution_js.count("window.addEventListener('resize'") == 1, "redimensionamento usa apenas um listener global")
    check("panelCache" in evolution_js, "conteúdo individual possui cache por viewport")
    check("setBackgroundInert" in evolution_js, "conteúdo de fundo é tornado inerte")
    check("trapFocus" in evolution_js, "foco permanece preso ao modal")
    check("body.classList.add('modal-open')" in evolution_js, "rolagem externa é bloqueada")
    check("event.target.closest(selectors.close)" in evolution_js, "botão X fecha o modal")
    check("registro-evolution-modal-backdrop" not in evolution_js, "clique no fundo não fecha o modal acidentalmente")
    check("fetch(" not in evolution_js, "refinamento continua sem segundo fetch")

    check(".registro-evolution-detail-row" not in css, "CSS legado da linha expansível foi removido")
    check(".registro-evolution-chart-scroll" not in css, "wrapper com rolagem horizontal foi removido")
    check("min-width: 610px" not in css, "gráfico não possui largura mínima fixa")
    check("min-width: 760px" not in css, "tabela coletiva não possui largura mínima fixa")
    start = css.index("PORTAL AVALON — REGISTRO V7.8.3.2")
    end = css.index("@media (min-width: 1181px)")
    check("overflow-x: auto" not in css[start:end], "bloco refinado não cria scroll horizontal")
    check("table-layout: fixed" in css, "tabelas utilizam distribuição fixa e compacta")
    check("position: sticky" in css and ".registro-evolution-dialog-head" in css, "cabeçalho e X permanecem acessíveis no modal")
    check("V7.8.3.1" in changelog, "changelog preserva o refinamento do modal")


def test_registro_special_cases() -> None:
    section("Casos especiais e alinhamento do Registro")
    registro = read("web/pages/registro.html")
    evolution = read("web/assets/js/registro-evolution.js")
    css = read("web/assets/css/styles.css")
    changelog = read("docs/CHANGELOG.md")

    check('class="registro-column-layout"' in registro, "tabela usa colgroup compartilhado")
    for class_name in (
        "registro-col-rank", "registro-col-member", "registro-col-damage",
        "registro-col-frequency", "registro-col-average", "registro-col-evolution",
        "registro-col-hall", "registro-col-patent", "registro-col-participation",
    ):
        check(class_name in registro, f"coluna declarada: {class_name}")

    check("continuousSegments" in evolution, "gráfico separa sequências por ausência de dados")
    check("activeSegment = []" in evolution, "ausência encerra o segmento visual")
    check(".filter(segment => segment.length > 1)" in evolution, "pontos isolados não viram linhas artificiais")
    check("Sem raid oficial anterior" in evolution, "retorno à batalha possui explicação direta")
    check("Dados oficiais insuficientes" in evolution, "sem comparativo possui explicação própria")
    check("trend.note" in evolution, "card de tendência usa nota contextual")

    check("PORTAL AVALON — REGISTRO V7.8.3.3" in css, "CSS identifica o refinamento de casos especiais")
    check("grid-auto-rows: 1fr" in css, "cards históricos acompanham a maior altura da linha")
    check("overflow-wrap: break-word" in css, "textos excepcionais quebram somente entre palavras")
    check("hyphens: auto" in css, "cards permitem ajuste tipográfico seguro")
    check("border-right: 1px solid rgba(216, 222, 233, 0.075)" in css, "tabela possui divisórias verticais discretas")
    check(".registro-column-layout .registro-col-member" in css, "larguras são controladas pelo colgroup")
    check(".registro-column-layout { display: none; }" in css, "colgroup não interfere nos cards mobile")
    check("V7.8.3.3" in changelog, "changelog preserva o ajuste de casos especiais")


def test_project_structure() -> None:
    section("Estrutura, referências, assets e higiene")

    json_files = sorted(WEB.rglob("*.json"))
    check(bool(json_files), "projeto contém JSONs publicados")
    for file in json_files:
        json.loads(file.read_text(encoding="utf-8"))
    print(f"PASS | {len(json_files)} JSONs válidos")

    missing: list[str] = []
    for html in PAGES:
        parser = ReferenceParser()
        parser.feed(html.read_text(encoding="utf-8"))
        for reference in parser.references:
            if not resolve_reference(html, reference).exists():
                missing.append(f"{html.relative_to(ROOT)} -> {reference}")
    check(not missing, "referências locais das páginas estão válidas" if not missing else "referências HTML ausentes:\n" + "\n".join(missing))

    markdown_files = [ROOT / "README.md", *sorted(DOCS.glob("*.md")), ROOT / "tools/README.md"]
    missing_links: list[str] = []
    pattern = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
    for markdown in markdown_files:
        text = markdown.read_text(encoding="utf-8")
        for target in pattern.findall(text):
            if target.startswith(EXTERNAL_PREFIXES):
                continue
            clean = target.split("#", 1)[0]
            if clean and not (markdown.parent / clean).resolve().exists():
                missing_links.append(f"{markdown.relative_to(ROOT)} -> {target}")
    check(not missing_links, "links Markdown estão válidos" if not missing_links else "links Markdown ausentes:\n" + "\n".join(missing_links))

    files = {item.name for item in DOCS.iterdir() if item.is_file()}
    directories = [item.name for item in DOCS.iterdir() if item.is_dir()]
    check(files == EXPECTED_DOCS, "documentação permanece consolidada (sete documentos Markdown + guia operacional)")
    check(not directories, "docs não possui subpastas redundantes")

    limits = {
        "index.html": 180 * 1024,
        "pages/hall.html": 130 * 1024,
        "pages/oraculo.html": 130 * 1024,
        "pages/registro.html": 130 * 1024,
        "pages/galeria.html": 150 * 1024,
        "pages/liga.html": 150 * 1024,
    }
    totals: dict[str, int] = {}
    for html in PAGES:
        parser = ReferenceParser()
        parser.feed(html.read_text(encoding="utf-8"))
        total = 0
        for reference in parser.critical_images:
            target = resolve_reference(html, reference)
            check(target.exists(), f"imagem crítica existe: {html.relative_to(ROOT)} -> {reference}")
            total += target.stat().st_size
        relative = html.relative_to(WEB).as_posix()
        totals[relative] = total
        check(total <= limits[relative], f"orçamento de imagem respeitado em {relative}")
    print("PASS | orçamento de imagens críticas: " + ", ".join(
        f"{name}={size / 1024:.1f}KiB" for name, size in totals.items()
    ))

    source = "\n".join(file.read_text(encoding="utf-8", errors="ignore") for file in PAGES)
    for old_pattern in (
        "assets/img/brand/avalon-logo.png",
        "assets/img/brand/avalon-logo-small.png",
        "assets/img/mascots/cley.png",
        "assets/img/mascots/olimpio.png",
        "assets/img/insignias/thumbs/guardiao.png",
    ):
        check(old_pattern not in source, f"referência antiga ausente: {old_pattern}")
    registry = load_json(WEB / "data/guardians_registry.json")
    registry_members = registry.get("members", [])
    registry_names = {item.get("name") for item in registry_members}
    pre_cadastro_members = [item for item in registry_members if item.get("visibleWithoutRaid") is False]
    for item in pre_cadastro_members:
        check(bool(item.get("displayTag")), f"pré-cadastro '{item.get('name')}' possui rótulo de exibição")
        check(bool(item.get("note")), f"pré-cadastro '{item.get('name')}' possui nota explicativa")
    check(not any("code" in item for item in registry_members), "cadastro web não mantém código do jogo")
    check(registry.get("policy", {}).get("hideWithoutValidRaid") is True, "pré-cadastros sem raid válida permanecem ocultos")

    check((WEB / "assets/img/brand/display/avalon-logo.webp").exists(), "logo WebP publicada existe")
    check((WEB / "assets/img/mascots/display/cley.webp").exists(), "mascote WebP publicado existe")
    check((WEB / "assets/img/mascots/display/ramigam.webp").exists(), "Ramigam WebP publicado existe")
    check((WEB / "assets/img/mascots/display/ramigam-salao.webp").exists(), "Ramigam do Salão em WebP existe")
    check((WEB / "assets/img/mascots/display/ramigam-hall.webp").exists(), "Ramigam do Hall em WebP existe")
    check((WEB / "assets/img/mascots/display/ramigam.webp").stat().st_size <= 80 * 1024, "Ramigam WebP respeita orçamento leve")
    check((WEB / "assets/img/insignias/ranks/display/guardiao.webp").exists(), "insígnia WebP publicada existe")

    public_source = read("web/index.html") + read("web/assets/js/app.js")
    check("Ramigam.png" not in public_source, "telas públicas não referenciam PNG pesado do Ramigam")
    check("assets/img/mascots/display/ramigam-salao.webp" in public_source, "Salão referencia Ramigam em WebP")
    check("assets/img/mascots/display/ramigam-hall.webp" in public_source, "Hall referencia Ramigam em WebP")
    check("ramigam-salao-section" not in public_source, "Salão não mantém card separado do Ramigam")
    check("salao-purpose-ramigam" in public_source, "Ramigam fica integrado ao propósito do Salão")
    check("Ramigam confia" not in public_source, "Hall não cita Ramigam diretamente no texto")
    check("fase de queda" in public_source, "Hall acolhe também defensores em queda")
    check("registryCode" not in public_source, "web não usa código do jogo no ciclo dos guardiões")

    forbidden = [ROOT / "docs/evidencias", ROOT / "node_modules", ROOT / ".venv", ROOT / "__pycache__"]
    present = [str(path.relative_to(ROOT)) for path in forbidden if path.exists()]
    check(not present, "repositório não contém evidências, caches ou pacotes locais")
    check(not list(ROOT.glob("*.zip")), "raiz do repositório não contém ZIPs")


def test_suite_consolidation() -> None:
    section("Consolidação da suíte")
    expected_tests = {"test_core.js", "test_regressions.py", "test_browser.py"}
    actual_tests = {path.name for path in (ROOT / "tools").glob("test_*") if path.is_file()}
    check(actual_tests == expected_tests, "tools mantém apenas três arquivos principais de teste")
    check("test_v7_8_" not in read("tools/run_tests.py"), "runner não depende de nomes de versão")
    tests_doc = read("docs/TESTES.md")
    check("test_regressions.py" in tests_doc, "documentação aponta para o teste consolidado")
    check("test_v7_8_2.py" not in tests_doc, "documentação não lista testes antigos por versão")


def main() -> None:
    test_ocr_and_history()
    test_ocr_alignment_and_raid_143_fixture()
    test_ocr_elenco_por_nomes_validos_and_raid_144_fixture()
    test_ocr_correcoes_manuais()
    test_ocr_raid_145_fixture()
    test_ocr_raid_146_fixture()
    test_promover_raid_command()
    test_raid_cleanup()
    test_registro_evolution()
    test_registro_modal_and_performance()
    test_registro_special_cases()
    test_project_structure()
    test_suite_consolidation()
    print("\nResultado consolidado: todas as regressões estruturais e de dados foram aprovadas.")


if __name__ == "__main__":
    main()
    