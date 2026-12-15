"""Lógica pura do PokeGG: tipos, fraquezas, counter, time e guia 30s.

Sem rede aqui — tudo recebe dados já carregados (PokéAPI via cache/seed),
para ser testável sem mock de HTTP.
"""

TIPOS_PT = {
    "normal": "Normal", "fire": "Fogo", "water": "Água", "electric": "Elétrico",
    "grass": "Planta", "ice": "Gelo", "fighting": "Lutador", "poison": "Veneno",
    "ground": "Terra", "flying": "Voador", "psychic": "Psíquico", "bug": "Inseto",
    "rock": "Pedra", "ghost": "Fantasma", "dragon": "Dragão", "dark": "Sombrio",
    "steel": "Aço", "fairy": "Fada",
}
TODOS_TIPOS = list(TIPOS_PT)


def multiplicador(tipo_ataque, tipos_defensor, chart):
    """Dano de um tipo de ataque contra 1-2 tipos defensores (0, 0.25, 0.5, 1, 2, 4)."""
    mult = 1.0
    rel = chart.get(tipo_ataque, {})
    for defesa in tipos_defensor:
        if defesa in rel.get("sem_efeito", []):
            mult *= 0
        elif defesa in rel.get("dobro", []):
            mult *= 2
        elif defesa in rel.get("metade", []):
            mult *= 0.5
    return mult


def fraquezas(tipos_defensor, chart):
    """Mapa tipo_ataque -> multiplicador para todos os 18 tipos."""
    return {t: multiplicador(t, tipos_defensor, chart) for t in TODOS_TIPOS}


def resumo_defensivo(tipos_defensor, chart):
    f = fraquezas(tipos_defensor, chart)
    return {
        "fraco_a": [{"tipo": t, "tipo_pt": TIPOS_PT.get(t, t), "mult": m}
                    for t, m in sorted(f.items(), key=lambda x: -x[1]) if m > 1],
        "resiste_a": [{"tipo": t, "tipo_pt": TIPOS_PT.get(t, t), "mult": m}
                      for t, m in sorted(f.items(), key=lambda x: x[1]) if 0 < m < 1],
        "imune_a": [{"tipo": t, "tipo_pt": TIPOS_PT.get(t, t), "mult": 0}
                    for t, m in f.items() if m == 0],
    }


def papel(stats):
    """Leitura de papel a partir dos stats base (rotulada como leitura, não dado oficial)."""
    atk, spa, spe = stats["attack"], stats["special-attack"], stats["speed"]
    bulk = stats["hp"] + stats["defense"] + stats["special-defense"]
    if spe >= 100 and max(atk, spa) >= 100:
        base = "Atacante rápido"
    elif max(atk, spa) >= 120:
        base = "Atacante pesado"
    elif bulk >= 280:
        base = "Tanque / suporte defensivo"
    elif spe >= 90:
        base = "Suporte rápido / utilidade"
    else:
        base = "Equilibrado"
    lado = "físico" if atk > spa + 10 else "especial" if spa > atk + 10 else "misto"
    return f"{base} ({lado})"


def guia_30s(poke, chart):
    stats = poke["stats"]
    resumo = resumo_defensivo(poke["tipos"], chart)
    fracos = ", ".join(f"{x['tipo_pt']} x{x['mult']:g}" for x in resumo["fraco_a"][:3]) or "nenhuma fraqueza"
    return {
        "papel": papel(stats),
        "velocidade_base": stats["speed"],
        "habilidades": poke["habilidades"],
        "cuidado_com": fracos,
        "leitura": "Guia derivado de stats base e tipos (PokéAPI). Não é moveset/item oficial do Champions.",
    }


def _pontos_defesa(dano_recebido):
    """Imunidade vale mais que resistência; x4 machuca mais que x2."""
    return {0: 18, 0.25: 14, 0.5: 10, 1: 0, 2: -15, 4: -30}.get(
        dano_recebido, 0)


def counters(alvo, candidatos, chart, limite=8):
    """Rankeia counters: bate super efetivo no alvo, resiste ao STAB dele, velocidade/ataque."""
    resultado = []
    for cand in candidatos:
        if cand["nome"] == alvo["nome"]:
            continue
        melhor_ataque = max(
            (multiplicador(t, alvo["tipos"], chart), t) for t in cand["tipos"])
        dano_recebido = max(
            multiplicador(t, cand["tipos"], chart) for t in alvo["tipos"])
        stats = cand["stats"]
        ataque = max(stats["attack"], stats["special-attack"])
        score = (melhor_ataque[0] * 30 + _pontos_defesa(dano_recebido)
                 + stats["speed"] / 10 + ataque / 20)
        motivos = []
        if melhor_ataque[0] > 1:
            motivos.append(f"STAB {TIPOS_PT.get(melhor_ataque[1], melhor_ataque[1])} bate x{melhor_ataque[0]:g} nele")
        if dano_recebido == 0:
            motivos.append("imune ao STAB dele")
        elif dano_recebido < 1:
            motivos.append("resiste ao STAB dele")
        elif dano_recebido > 1:
            motivos.append(f"cuidado: apanha x{dano_recebido:g} do STAB dele")
        if stats["speed"] > alvo["stats"]["speed"]:
            motivos.append(f"mais rápido ({stats['speed']} > {alvo['stats']['speed']} de velocidade base)")
        resultado.append({
            "id": cand.get("id"), "nome": cand["nome"], "tipos": cand["tipos"],
            "tipos_pt": [TIPOS_PT.get(t, t) for t in cand["tipos"]],
            "sprite": cand.get("sprite"), "score": round(score, 1),
            "mult_ataque": melhor_ataque[0],
            "porque": "; ".join(motivos) or "stats sólidos para a troca",
        })
    resultado.sort(key=lambda x: -x["score"])
    return resultado[:limite]


def analisar_time(time, chart):
    """Buracos de tipo e cobertura ofensiva de um time de até 6."""
    buracos, cobertura = {}, {}
    for tipo in TODOS_TIPOS:
        fracos = [p["nome"] for p in time
                  if multiplicador(tipo, p["tipos"], chart) > 1]
        if fracos:
            buracos[tipo] = {"tipo_pt": TIPOS_PT[tipo], "quantos": len(fracos),
                             "quem": fracos}
        bate = [p["nome"] for p in time
                if any(multiplicador(t, [tipo], chart) > 1 for t in p["tipos"])]
        cobertura[tipo] = {"tipo_pt": TIPOS_PT[tipo], "coberto": bool(bate),
                           "quem": bate}
    alertas = [f"{v['quantos']} do time fracos a {v['tipo_pt']}"
               for v in sorted(buracos.values(), key=lambda x: -x["quantos"])
               if v["quantos"] >= 3]
    sem_cobertura = [v["tipo_pt"] for v in cobertura.values() if not v["coberto"]]
    return {"tamanho": len(time), "buracos": buracos, "cobertura": cobertura,
            "alertas": alertas, "sem_cobertura_ofensiva": sem_cobertura,
            "nota": "Cobertura ofensiva conta só STAB (tipo do próprio "
                    "Pokémon); golpe de cobertura fora do tipo não entra."}
