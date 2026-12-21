# ==========================================================================
# MÓDULO: COMMODITY INTELLIGENCE  (Early Signals)
# --------------------------------------------------------------------------
# VERSÃO 2 — SEM PLANILHA MANUAL
#   Lê o arquivo gerado AUTOMATICAMENTE pelo precos_agro.py:
#       dados_precos/Precos_Agro.xlsx
#         • aba Chicago_Mensal -> benchmark internacional (média mensal do front month,
#           CBOT/ICE via Yahoo Finance): soja, milho, café, açúcar, algodão, trigo
#         • aba CEPEA_Mensal   -> preços regionais no Brasil (média mensal CEPEA/Esalq)
#   Calcula (igual à v1): Preço atual | Δ M/M | Δ A/A | Média 5 anos | Percentil
#   histórico | Farol | Tendência (momentum 3m + sazonalidade) | Regionais.
#
#   Laranja e Cana não existem no precos_agro.py. Elas continuam sendo lidas da
#   planilha antiga (data/precos_agricolas_latest.xlsx) SÓ SE ela existir e estiver
#   em dia (até TOLERANCIA_MESES de defasagem). Caso contrário o card não aparece.
#
#   A interface é a mesma da v1: processar_commodities(xlsx_path) -> (lista, aviso).
#   Não é preciso alterar o gerador nem o render_commodities.py.
# ==========================================================================
import datetime
import unicodedata
from pathlib import Path

try:
    import openpyxl
except ImportError:
    openpyxl = None

PASTA = Path(__file__).resolve().parent
ARQ_PRECOS_AGRO = PASTA / "dados_precos" / "Precos_Agro.xlsx"

MESES_PT = ['JAN', 'FEV', 'MAR', 'ABR', 'MAI', 'JUN',
            'JUL', 'AGO', 'SET', 'OUT', 'NOV', 'DEZ']

# Mês em curso tem média parcial (poucos pregões) -> por padrão o card usa o último MÊS FECHADO.
INCLUIR_MES_CORRENTE = False
TOLERANCIA_MESES = 1

FONTE_BOLSA = "CME Group & ICE Futures (US) — média mensal do contrato front month (via Yahoo Finance)"
FONTE_CEPEA = "CEPEA/Esalq (licença CC BY-NC 4.0)"
KG_BUSHEL_TRIGO = 27.2155

# Produto = nome do produto na aba Chicago_Mensal do Precos_Agro.xlsx
# conv     = multiplicador aplicado ao Preco_bolsa (que vem em US$/unidade) para a unidade do card
# regionais: indicador da aba CEPEA_Mensal (nome exato; se não achar, procura por todas as 'chaves')
COMMODITIES = {
    "soja":    {"produto": "SOJA", "conv": 1.0, "unidade": "US$/bushel", "icone": "🌱",
                "nome": {"pt": "Soja (CBOT)", "en": "Soybean (CBOT)", "es": "Soja (CBOT)"},
                "regionais": [{"uf": "PR", "indicador": "SOJA Parana", "chaves": ["SOJA", "PARANA"],
                               "excluir": ["PARANAGUA"], "unidade": "R$/sc 60kg"},
                              {"uf": "PGUÁ", "indicador": "SOJA Paranagua", "chaves": ["SOJA", "PARANAGUA"],
                               "unidade": "R$/sc 60kg"}]},
    "milho":   {"produto": "MILHO", "conv": 1.0, "unidade": "US$/bushel", "icone": "🌽",
                "nome": {"pt": "Milho (CBOT)", "en": "Corn (CBOT)", "es": "Maíz (CBOT)"},
                "regionais": [{"uf": "SP", "indicador": "MILHO", "chaves": ["MILHO"], "unidade": "R$/sc 60kg"}]},
    "cafe":    {"produto": "CAFE", "conv": 100.0, "unidade": "¢/lb", "icone": "☕",
                "nome": {"pt": "Café Arábica (ICE NY)", "en": "Arabica Coffee (ICE NY)", "es": "Café Arábica (ICE NY)"},
                "regionais": [{"uf": "SP", "indicador": "CAFE Arabica", "chaves": ["CAFE", "ARABICA"],
                               "unidade": "R$/sc 60kg"}]},
    "acucar":  {"produto": "ACUCAR", "conv": 100.0, "unidade": "¢/lb", "icone": "🍬",
                "nome": {"pt": "Açúcar (ICE NY)", "en": "Sugar (ICE NY)", "es": "Azúcar (ICE NY)"},
                "regionais": [{"uf": "SP", "indicador": "ACUCAR SP", "chaves": ["ACUCAR"], "excluir": ["SANTOS"],
                               "unidade": "R$/sc 50kg"}]},
    "algodao": {"produto": "ALGODAO", "conv": 100.0, "unidade": "¢/lb", "icone": "🧵",
                "nome": {"pt": "Algodão (ICE NY)", "en": "Cotton (ICE NY)", "es": "Algodón (ICE NY)"},
                "regionais": [{"uf": "BR", "indicador": "ALGODAO", "chaves": ["ALGODAO"],
                               "unidade": "R$ ¢/lb-peso"}]},
    # Trigo: a v1 usava US SRW em US$/t; aqui é o CBOT (ZW = SRW) convertido de US$/bu para US$/t
    "trigo":   {"produto": "TRIGO", "conv": 1000.0 / KG_BUSHEL_TRIGO, "unidade": "US$/t", "icone": "🌾",
                "nome": {"pt": "Trigo (CBOT SRW)", "en": "Wheat (CBOT SRW)", "es": "Trigo (CBOT SRW)"},
                "regionais": [{"uf": "PR", "indicador": "TRIGO PR", "chaves": ["TRIGO", "PR"], "unidade": "R$/t"},
                              {"uf": "RS", "indicador": "TRIGO RS", "chaves": ["TRIGO", "RS"], "unidade": "R$/t"}]},
}

# Cards que só existem na planilha antiga (opcionais).
LEGADO = {
    "laranja": {"abas_candidatas": ["Demais AGRÍCOLAS", "Demais Agrícolas", "Laranja", "Citros"],
                "chaves": ["LARANJA", "INDUSTRIA"], "excluir": ["MESA"],
                "unidade": "R$/40,8 kg", "icone": "🍊",
                "fonte": "CEPEA/ESALQ - Laranja Indústria (SP)",
                "nome": {"pt": "Laranja Indústria (SP)", "en": "Orange, Processing (SP)", "es": "Naranja Industria (SP)"}},
    "cana":    {"abas_candidatas": ["Cana", "Demais AGRÍCOLAS", "Demais Agrícolas"],
                "chaves": ["CANA"], "excluir": ["ICE", "ACUCAR", "AZUCAR", "ETANOL", "ANIDRO", "HIDRATADO"],
                "unidade": "R$/t", "icone": "🎋",
                "fonte": "CONSECANA/CEPEA - Cana-de-açúcar (SP)",
                "nome": {"pt": "Cana-de-açúcar (SP)", "en": "Sugarcane (SP)", "es": "Caña de azúcar (SP)"}},
}


# --------------------------------------------------------------------------
# Utilidades
# --------------------------------------------------------------------------
def _norm(txt):
    if txt is None:
        return ""
    s = unicodedata.normalize("NFKD", str(txt))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.upper().split())


def _ym(v):
    """Célula de mês -> (ano, mes). Aceita datetime/date ou texto 'mm/aaaa' / 'aaaa-mm-dd'."""
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.year, v.month
    s = str(v or "").strip()
    try:
        if "/" in s:
            m, a = s.split("/")[-2:]
            return int(a[:4]), int(m)
        return int(s[:4]), int(s[5:7])
    except (ValueError, IndexError):
        return None


def _limite():
    hoje = datetime.date.today()
    return (hoje.year, hoje.month) if INCLUIR_MES_CORRENTE else \
        ((hoje.year, hoje.month - 1) if hoje.month > 1 else (hoje.year - 1, 12))


def _ler_aba(wb, nome):
    if nome not in wb.sheetnames:
        return []
    ws = wb[nome]
    linhas = list(ws.iter_rows(values_only=True))
    if not linhas:
        return []
    cab = [str(c or "").strip() for c in linhas[0]]
    return [dict(zip(cab, l)) for l in linhas[1:] if any(x is not None for x in l)]


def _serie(regs, campo_mes, campo_valor, conv=1.0):
    lim = _limite()
    d = {}
    for r in regs:
        ym = _ym(r.get(campo_mes))
        v = r.get(campo_valor)
        if ym and isinstance(v, (int, float)) and ym <= lim:
            d[ym] = float(v) * conv
    return [(a, m, v) for (a, m), v in sorted(d.items())]


def _achar_indicador(nomes, reg):
    if reg["indicador"] in nomes:
        return reg["indicador"]
    ch = [_norm(c) for c in reg.get("chaves", [])]
    ex = [_norm(e) for e in reg.get("excluir", [])]
    for n in sorted(nomes):
        t = _norm(n)
        if all(c in t for c in ch) and not any(e in t for e in ex):
            return n
    return None


# --------------------------------------------------------------------------
# Cálculos (iguais à v1)
# --------------------------------------------------------------------------
def _percentil(valor, historico):
    if not historico:
        return None
    return round(100.0 * sum(1 for v in historico if v <= valor) / len(historico), 0)


def _farol(delta_mm, valor_atual, media_5a):
    if delta_mm is None or media_5a is None:
        return "incerto"
    if delta_mm > 0.5 and valor_atual >= media_5a:
        return "positivo"
    if delta_mm < -0.5 and valor_atual < media_5a:
        return "negativo"
    return "incerto"


def _tendencia_futura(serie):
    """Momentum 3m (60%) + sazonalidade histórica do mês seguinte (40%)."""
    if len(serie) < 4:
        return {"classe": "estavel", "seta": "▬", "pt": "Estável", "en": "Stable", "es": "Estable", "forca": 0.0}
    ult = [v for (_, _, v) in serie[-4:]]
    variacoes = [100.0 * (ult[i] - ult[i - 1]) / ult[i - 1] for i in range(1, len(ult)) if ult[i - 1]]
    momentum = sum(variacoes) / len(variacoes) if variacoes else 0.0
    _, mes_atual, _ = serie[-1]
    mes_seguinte = mes_atual % 12 + 1
    por_mes = {(a, m): v for (a, m, v) in serie}
    saz = []
    for (a, m), v in por_mes.items():
        if m == mes_atual:
            prox = por_mes.get((a + 1 if mes_seguinte == 1 else a, mes_seguinte))
            if prox and v:
                saz.append(100.0 * (prox - v) / v)
    score = 0.6 * momentum + 0.4 * (sum(saz) / len(saz) if saz else 0.0)
    if score > 1.0:
        return {"classe": "positivo", "seta": "▲", "pt": "Alta", "en": "Up", "es": "Alza", "forca": round(score, 1)}
    if score < -1.0:
        return {"classe": "negativo", "seta": "▼", "pt": "Baixa", "en": "Down", "es": "Baja", "forca": round(score, 1)}
    return {"classe": "estavel", "seta": "▬", "pt": "Estável", "en": "Stable", "es": "Estable", "forca": round(score, 1)}


def _delta(serie):
    if len(serie) >= 2 and serie[-2][2]:
        return round(100.0 * (serie[-1][2] - serie[-2][2]) / serie[-2][2], 1)
    return None


def calcular_commodity(serie, cfg, regionais=None):
    if not serie:
        return None
    ano_a, mes_a, preco_atual = serie[-1]
    delta_aa = None
    for (ano, mes, val) in serie:
        if (ano, mes) == (ano_a - 1, mes_a) and val:
            delta_aa = round(100.0 * (preco_atual - val) / val, 1)
            break
    ult_60 = [v for (_, _, v) in serie[-60:]]
    media_5a = round(sum(ult_60) / len(ult_60), 2) if ult_60 else None
    historico = [v for (_, _, v) in serie]
    delta_mm = _delta(serie)
    return {
        "id": None, "nome": cfg["nome"], "icone": cfg["icone"], "unidade": cfg["unidade"],
        "preco_atual": round(preco_atual, 2), "ano_ref": ano_a, "mes_ref_idx": mes_a,
        "mes_ref": f"{MESES_PT[mes_a - 1]}/{ano_a}",
        "delta_mm": delta_mm, "delta_aa": delta_aa, "media_5a": media_5a,
        "minimo": round(min(historico), 2), "maximo": round(max(historico), 2),
        "percentil": _percentil(preco_atual, historico),
        "tendencia": _farol(delta_mm, preco_atual, media_5a),
        "tendencia_futura": _tendencia_futura(serie),
        "regionais": regionais or [],
        "fonte": cfg.get("fonte", FONTE_BOLSA),
    }


# --------------------------------------------------------------------------
# Fonte 1: Precos_Agro.xlsx (automático)
# --------------------------------------------------------------------------
def _de_precos_agro(caminho):
    wb = openpyxl.load_workbook(caminho, read_only=True, data_only=True)
    chic = _ler_aba(wb, "Chicago_Mensal")
    cep = _ler_aba(wb, "CEPEA_Mensal")
    wb.close()
    print(f"   📂 Precos_Agro.xlsx: {len(chic)} linhas Chicago_Mensal | {len(cep)} linhas CEPEA_Mensal")
    cep_por_ind = {}
    for r in cep:
        cep_por_ind.setdefault(str(r.get("Indicador") or ""), []).append(r)
    resultados = []
    for cid, cfg in COMMODITIES.items():
        try:
            regs = [r for r in chic if _norm(r.get("Produto")) == cfg["produto"]]
            serie = _serie(regs, "Mes", "Preco_bolsa", cfg["conv"])
            if not serie:
                print(f"   ⚠️ {cid}: sem série de bolsa em Chicago_Mensal (card não será gerado).")
                continue
            regionais = []
            for reg in cfg.get("regionais", []):
                ind = _achar_indicador(cep_por_ind.keys(), reg)
                s = _serie(cep_por_ind.get(ind, []), "Mes", "Media_mensal_R$") if ind else []
                if s:
                    regionais.append({"uf": reg["uf"], "unidade": reg["unidade"],
                                      "preco": round(s[-1][2], 2), "delta_mm": _delta(s)})
            m = calcular_commodity(serie, cfg, regionais)
            if regionais:
                m["fonte"] = f"{FONTE_BOLSA} | Regionais: {FONTE_CEPEA}"
            m["id"] = cid
            resultados.append(m)
            tf = m["tendencia_futura"]
            print(f"   ✅ {cid}: {m['preco_atual']} {cfg['unidade']} ({m['mes_ref']}) M/M {m['delta_mm']}% | "
                  f"tendência: {tf['seta']} {tf['pt']} ({tf['forca']}) | regionais: {len(regionais)} | "
                  f"histórico {len(serie)} meses")
        except Exception as e:
            print(f"   ❌ Erro em '{cid}': {e}")
    return resultados


# --------------------------------------------------------------------------
# Fonte 2 (opcional): planilha antiga, só para Laranja e Cana
# --------------------------------------------------------------------------
def _extrair_serie_legado(ws, col_idx, row_start=7, row_end=500):
    serie, ano_atual = [], None
    for r in range(row_start, row_end + 1):
        ano_cell = ws.cell(row=r, column=1).value
        mes_cell = ws.cell(row=r, column=2).value
        val = ws.cell(row=r, column=col_idx).value
        if ano_cell is not None:
            try:
                ano_atual = int(ano_cell)
            except (ValueError, TypeError):
                pass
        if mes_cell is None or ano_atual is None:
            continue
        mes_str = str(mes_cell).strip().upper()[:3]
        if mes_str in MESES_PT and isinstance(val, (int, float)):
            serie.append((ano_atual, MESES_PT.index(mes_str) + 1, float(val)))
    return serie


def _localizar_coluna(ws, chaves, excluir=None):
    excluir = [_norm(e) for e in (excluir or [])]
    chaves = [_norm(k) for k in chaves]
    for c in range(3, 81):
        texto = " ".join(p for p in (_norm(ws.cell(row=r, column=c).value) for r in range(1, 7)) if p)
        if texto and all(k in texto for k in chaves) and not any(e in texto for e in excluir):
            return c
    return None


def _de_planilha_legado(caminho):
    if not caminho or not Path(caminho).exists():
        print("   ℹ️ Laranja/Cana: planilha antiga ausente -> cards não gerados (sem fonte automática).")
        return []
    wb = openpyxl.load_workbook(caminho, data_only=True)
    hoje = datetime.date.today()
    saida = []
    for cid, cfg in LEGADO.items():
        for aba in cfg["abas_candidatas"]:
            if aba not in wb.sheetnames:
                continue
            col = _localizar_coluna(wb[aba], cfg["chaves"], cfg["excluir"])
            if not col:
                continue
            m = calcular_commodity(_extrair_serie_legado(wb[aba], col), cfg)
            if not m:
                break
            dif = (hoje.year - m["ano_ref"]) * 12 + (hoje.month - m["mes_ref_idx"])
            if dif > TOLERANCIA_MESES + (0 if INCLUIR_MES_CORRENTE else 1):
                print(f"   ⚠️ {cid}: planilha antiga parada em {m['mes_ref']} -> card omitido (desatualizado).")
                break
            m["id"] = cid
            saida.append(m)
            print(f"   ✅ {cid} (planilha antiga): {m['preco_atual']} {cfg['unidade']} ({m['mes_ref']})")
            break
    wb.close()
    return saida


# --------------------------------------------------------------------------
def _checar_frescor(resultados):
    if not resultados:
        return resultados, None
    hoje = datetime.datetime.now()
    ano_ref, mes_ref_idx = max((r["ano_ref"], r["mes_ref_idx"]) for r in resultados)
    dif = (hoje.year - ano_ref) * 12 + (hoje.month - mes_ref_idx)
    tolerancia = TOLERANCIA_MESES + (0 if INCLUIR_MES_CORRENTE else 1)
    aviso = None
    if dif > tolerancia:
        aviso = (f"⚠️ ATENÇÃO: preços até {MESES_PT[mes_ref_idx - 1]}/{ano_ref}, "
                 f"mas estamos em {MESES_PT[hoje.month - 1]}/{hoje.year} ({dif} mês(es) de defasagem).")
        print(aviso)
    for r in resultados:
        r["dados_desatualizados"] = bool(aviso)
    return resultados, aviso


def processar_commodities(xlsx_path=None):
    """Mesma assinatura da v1. xlsx_path = planilha antiga (opcional, só Laranja/Cana)."""
    if openpyxl is None:
        print("❌ openpyxl não instalado.")
        return [], "erro_openpyxl"
    if not ARQ_PRECOS_AGRO.exists():
        print(f"⚠️ {ARQ_PRECOS_AGRO} não encontrado (o precos_agro.py rodou antes?).")
        return [], "arquivo_ausente"
    try:
        resultados = _de_precos_agro(ARQ_PRECOS_AGRO)
    except Exception as e:
        print(f"❌ Erro ao ler Precos_Agro.xlsx: {e}")
        return [], "erro_leitura"
    try:
        resultados += _de_planilha_legado(xlsx_path)
    except Exception as e:
        print(f"   ⚠️ Laranja/Cana: erro na planilha antiga ({e}) -> cards omitidos.")
    return _checar_frescor(resultados)


if __name__ == "__main__":
    import json
    dados, aviso = processar_commodities(PASTA / "data" / "precos_agricolas_latest.xlsx")
    print("\n=== AVISO ===", aviso or "✅ em dia")
    print(json.dumps(dados, ensure_ascii=False, indent=2))
