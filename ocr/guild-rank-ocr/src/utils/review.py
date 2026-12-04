from copy import deepcopy
from pathlib import Path

from src.config import (
    CORRECOES_LINHAS_POR_RAID,
    STATUS_LINHA_CORRIGIDA,
    USAR_CORRECOES_LINHAS,
)


def correcoes_da_raid(raid_numero: int) -> dict:
    """Retorna somente as correções explicitamente cadastradas para a raid."""
    if not USAR_CORRECOES_LINHAS:
        return {}
    return CORRECOES_LINHAS_POR_RAID.get(int(raid_numero), {})


def _chave(imagem: str, linha) -> tuple[str, int]:
    """Chave tolerante: ``("img1.jpeg", 3)`` casa com ``Img1.jpg`` linha 3.

    O nome do print varia entre capturas (Img1.jpg, img1.jpeg...), e uma correção
    que deixa de casar por causa de maiúscula ou extensão seria ignorada em silêncio.
    """
    return (Path(str(imagem or "")).stem.casefold(), int(linha or 0))


def _correcoes_normalizadas(raid_numero: int) -> dict:
    normalizadas: dict = {}
    for (imagem, linha), correcao in correcoes_da_raid(raid_numero).items():
        chave = _chave(imagem, linha)
        if chave in normalizadas:
            raise ValueError(
                f"Correções duplicadas na Raid {raid_numero}: ({imagem!r}, {linha}) repete a linha {chave[0]}#{chave[1]}."
            )
        normalizadas[chave] = ((imagem, linha), correcao)
    return normalizadas


def correcoes_nao_aplicadas(registros: list[dict], raid_numero: int) -> list[tuple[str, int]]:
    """Correções cadastradas que não encontraram nenhuma linha lida (erro silencioso evitado)."""
    lidas = {_chave(r.get("imagem_origem"), r.get("linha")) for r in registros}
    return [original for chave, (original, _) in _correcoes_normalizadas(raid_numero).items() if chave not in lidas]


def aplicar_correcoes_raid(registros: list[dict], raid_numero: int) -> tuple[list[dict], list[dict]]:
    """Aplica correções revisadas sem alterar o OCR bruto.

    A chave inclui o número da raid indiretamente, pois apenas o bloco daquela
    raid é carregado. Assim, uma correção de uma coleta anterior nunca é usada
    silenciosamente na coleta atual.
    """
    correcoes = _correcoes_normalizadas(raid_numero)
    revisados = deepcopy(registros)
    aplicadas = []

    for registro in revisados:
        chave = (registro.get("imagem_origem", ""), int(registro.get("linha") or 0))
        achada = correcoes.get(_chave(*chave))
        if not achada:
            continue
        correcao = achada[1]

        antes = {
            "nome": registro.get("nome", ""),
            "frequencia": registro.get("frequencia", ""),
            "dano": registro.get("dano", ""),
            "status": registro.get("status", ""),
        }
        registro.update({
            "nome": correcao["nome"],
            "frequencia": str(correcao["frequencia"]),
            "dano": str(correcao["dano"]),
            "status": STATUS_LINHA_CORRIGIDA,
            "nome_metodo": "correcao_manual",
        })
        aplicadas.append({
            "raidNumber": int(raid_numero),
            "imagem_origem": chave[0],
            "linha": chave[1],
            "antes": antes,
            "depois": {
                "nome": registro["nome"],
                "frequencia": registro["frequencia"],
                "dano": int(registro["dano"]),
                "status": registro["status"],
            },
        })

    return revisados, aplicadas
