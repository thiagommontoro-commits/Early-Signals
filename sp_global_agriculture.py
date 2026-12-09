# -*- coding: utf-8 -*-
"""
S&P Global Connect - Global Agriculture + Costs and Margins -> Excel
====================================================================

1) Global Agriculture (Data Browser): baixa o dataset INTEIRO - todos os
   países, produtos e conceitos - pela API do Data Browser, página a página.
2) Costs and Margins > Production economics (abas Crops e Sugar): relatório
   Power BI do Connect; o PAT obtém o token do relatório e o script consulta
   o modelo Power BI diretamente (todas as geografias do modelo).

Gera um único Excel na pasta deste projeto, só com as abas em formato longo
(uma linha por ano - bom para modelos/Power BI).

COMO USAR
---------
1) Pacotes (uma vez só):
       pip install requests pandas openpyxl lxml

2) Credenciais do Personal Access Token (PAT) do S&P Connect no arquivo
   ".env" desta pasta (já criado):
       SPG_USER=usuario_do_PAT
       SPG_PASS=senha_do_PAT
   Quando trocar o PAT, edite só o .env. Não compartilhe esse arquivo.

3) Rode:
       python sp_global_agriculture.py
"""

import io
import os
import sys
import json
import base64
import getpass
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import urlparse, parse_qs

import requests
import pandas as pd

# =============================================================================
# CONFIGURAÇÃO - ajuste aqui
# =============================================================================

PASTA_PROJETO = os.path.dirname(os.path.abspath(__file__))

# Datasets do Data Browser baixados por completo (id -> nome usado no Excel).
DATASETS = {
    24: "Global Agriculture",
}
# Período das observações (o dataset vai de 1980 a 2055; mais anos = arquivo maior).
DATA_INICIO = "2018-01-01"
DATA_FIM = "2032-12-31"

# Consultas salvas do Data Browser (opcional; id -> nome). Trazem só o que foi
# filtrado na consulta. Ex.: {342214: "GA - consulta salva"}
CONSULTAS = {}

URL_DATABROWSER = "https://proxy.connect.spglobal.com/Databrowser/v1/"
URL_REFRESH = "https://proxy.connect.spglobal.com/databrowser/BasicAuth/excel/refresh/query"

# Painel Agribusiness > Costs and Margins (relatório Power BI do Connect).
# "tab": "Crops" ou "Sugar"; "moeda": código da moeda (USD, BRL, EUR...).
CUSTOS = [
    {"nome": "Production economics (US Dollar) - Crops", "aba": "ProdEcon_USD", "tab": "Crops", "moeda": "USD"},
]

URL_PBI = "https://proxy.connect.spglobal.com/pbi/v1/PowerBi/Get"

# Pasta e nome do Excel gerado (a data/hora é acrescentada automaticamente).
PASTA_SAIDA = PASTA_PROJETO
ARQUIVO_SAIDA = "SP_Global_Agriculture"

TIMEOUT = 300  # segundos
LIMITE_LINHAS_EXCEL = 1_048_575

# =============================================================================


def _carregar_env(caminho):
    """Lê KEY=VALUE do arquivo .env (sem sobrescrever variáveis já definidas)."""
    if not os.path.exists(caminho):
        return
    with open(caminho, encoding="utf-8-sig") as f:
        for linha in f:
            linha = linha.strip()
            if not linha or linha.startswith("#") or "=" not in linha:
                continue
            chave, valor = linha.split("=", 1)
            os.environ.setdefault(chave.strip(), valor.strip().strip('"').strip("'"))


def credenciais():
    _carregar_env(os.path.join(PASTA_PROJETO, ".env"))
    usuario = os.environ.get("SPG_USER") or input("Usuário do PAT: ").strip()
    senha = os.environ.get("SPG_PASS") or getpass.getpass("Senha do PAT: ")
    return usuario, senha


# =============================================================================
# DATA BROWSER - dataset completo (todos os países)
# =============================================================================

# (coluna no Excel, atributo do Data Browser)
_ATRIBUTOS_DB = [
    ("Product", "product"),
    ("Geography", "source_geographic_location"),
    ("Concept", "economic_concept"),
    ("Unit", "unit"),
    ("Series_type", "series_type"),
    ("Mnemonic", "mnemonic_display"),
    ("Source", "source"),
    ("Historical_edge", "historical_edge_date"),
    ("Last_update", "last_update"),
]
_POR_PAGINA = 100  # máximo aceito pela API


def _atributo(serie, chave):
    vals = serie.get("attributes", {}).get(chave) or [{}]
    return vals[0].get("displayName", "")


def baixar_dataset(dataset_id, nome, auth):
    print(f"Baixando {nome} (dataset {dataset_id}, todos os países)...")
    sessao = requests.Session()
    sessao.auth = auth
    filtros = {"keyword": "", "frequencyId": "Annual",
               "dataSet": {"id": dataset_id, "type": "dataSet"}, "taxonomy": []}
    periodo = {"isDefaultDateRange": False, "startDateMode": "customDate", "endDateMode": "customDate",
               "customStartDate": f"{DATA_INICIO}T12:00:00Z", "customEndDate": f"{DATA_FIM}T12:00:00Z",
               "isRollingPeriod": False, "hideEmptySeries": False}
    ordem = [{"sortOrder": "asc", "field": f} for f in
             ("product", "source_geographic_location", "economic_concept", "unit")]

    def pagina(offset):
        corpo = {"sort": ordem, "groupedColumns": [], "page": {"offset": offset, "hits": _POR_PAGINA},
                 "filters": filtros, "dateRange": periodo, "excludeObservations": False}
        for tentativa in range(3):
            try:
                r = sessao.post(URL_DATABROWSER + "search/grid", json=corpo, timeout=TIMEOUT)
                r.raise_for_status()
                return r.json()
            except requests.RequestException:
                if tentativa == 2:
                    raise

    primeira = pagina(0)
    total = primeira["totalCount"]
    if any(f.get("truncated") for f in primeira.get("availableFrequencies", [])):
        print("  AVISO: o Data Browser indicou resultado truncado.")
    offsets = range(_POR_PAGINA, total, _POR_PAGINA)
    with ThreadPoolExecutor(max_workers=6) as pool:
        paginas = [primeira] + list(pool.map(pagina, offsets))

    series = {}
    for p in paginas:
        for s in p["series"]:
            series[s["id"]["sourceId"]] = s
    print(f"  {len(series)} de {total} séries recebidas")
    if len(series) < total:
        print("  AVISO: faltaram séries; rode novamente se a diferença persistir.")

    largas, longas = [], []
    for sid, s in series.items():
        desc = {col: _atributo(s, chave) for col, chave in _ATRIBUTOS_DB}
        valores = {v["date"][:4]: v.get("value") for v in s.get("values", [])}
        largas.append({**desc, **valores})
        longas += [{**desc, "Period": ano, "Value": val} for ano, val in valores.items() if val is not None]

    largo = pd.DataFrame(largas)
    anos = sorted(c for c in largo.columns if c.isdigit())
    largo = largo[[c for c, _ in _ATRIBUTOS_DB] + anos].sort_values(["Product", "Geography", "Concept"])
    longo = pd.DataFrame(longas)
    longo.insert(0, "Dataset", nome)
    return largo.reset_index(drop=True), longo


def baixar_consulta(query_id, auth, sheet=1):
    print(f"Baixando consulta {query_id}...")
    r = requests.get(URL_REFRESH, params={"id": query_id, "sheet": sheet},
                     auth=auth, timeout=TIMEOUT)
    if r.status_code in (401, 403):
        raise RuntimeError(f"Acesso negado (HTTP {r.status_code}). Verifique o PAT "
                           f"e se a consulta {query_id} pertence à sua conta.")
    r.raise_for_status()
    texto = r.content.decode("utf-8-sig", errors="replace")
    if "<table" not in texto.lower():
        raise RuntimeError(f"Resposta inesperada para a consulta {query_id}: {texto[:300]}")
    return texto


def _vazia(linha):
    return linha.isna().all()


def interpretar(html, nome):
    """Converte o HTML do Data Browser em tabela larga + longa.

    O layout é: linhas de título, "Frequency: X", cabeçalho
    (Product | Geography | Concept | Unit | 2018 | 2019 ...), linhas de dados
    e, após uma linha vazia, legenda/rodapé. Pode haver mais de um bloco.
    """
    bruto = pd.read_html(io.StringIO(html), header=None)[0]
    largos, longos = [], []
    atualizado = next((str(v) for v in bruto.iloc[:10, 0] if str(v).startswith(("Updated", "Created"))), "")

    for i in range(len(bruto)):
        celulas = [str(v) for v in bruto.iloc[i] if pd.notna(v)]
        if len(celulas) != 1 or not celulas[0].startswith("Frequency:"):
            continue
        frequencia = celulas[0].split(":", 1)[1].strip()

        cab = bruto.iloc[i + 1]
        inicio = cab.first_valid_index()
        colunas = cab.loc[inicio:]
        fim = i + 2
        while fim < len(bruto) and not _vazia(bruto.iloc[fim]):
            fim += 1
        bloco = bruto.iloc[i + 2:fim].loc[:, colunas.index].copy()

        nomes = []
        for v in colunas:
            if isinstance(v, (int, float)) and pd.notna(v) and float(v).is_integer():
                v = str(int(v))
            else:
                v = str(v)
            nomes.append(v)
        n_desc = next(k for k, v in enumerate(nomes) if v[:4].isdigit())
        descritores, periodos = nomes[:n_desc], nomes[n_desc:]
        bloco.columns = nomes
        bloco[periodos] = bloco[periodos].apply(pd.to_numeric, errors="coerce")
        bloco.insert(0, "Frequency", frequencia)
        largos.append(bloco)

        longo = bloco.melt(id_vars=["Frequency"] + descritores, value_vars=periodos,
                           var_name="Period", value_name="Value").dropna(subset=["Value"])
        longos.append(longo)

    if not largos:
        raise RuntimeError(f"Não encontrei dados na consulta '{nome}'. O layout pode ter mudado.")

    largo = pd.concat(largos, ignore_index=True)
    longo = pd.concat(longos, ignore_index=True)
    longo.insert(0, "Query", nome)
    return largo, longo, atualizado


# =============================================================================
# COSTS AND MARGINS (Power BI embutido no Connect)
# =============================================================================

def _col(fonte, prop):
    return {"Column": {"Expression": {"SourceRef": {"Source": fonte}}, "Property": prop}}


def _nivel_geo(nivel):
    return {"HierarchyLevel": {"Expression": {"Hierarchy": {
        "Expression": {"SourceRef": {"Source": "a"}}, "Hierarchy": "Geography Hierarchy"}}, "Level": nivel}}


def _literal(v):
    return [{"Literal": {"Value": v}}]


# (nome da coluna no Excel, expressão Power BI)
_CAMPOS_CUSTOS = [
    ("Year", _col("a", "Year_new")),
    ("Commodity", _col("a", "Commodity")),
    ("Geography", _nivel_geo("Geography")),
    ("Region", _nivel_geo("Region")),
    ("Unit_Type", _col("a", "Unit_Type")),
    ("Category", _col("a", "L1")),
    ("Item", _col("a", "Database Item")),
    ("Units", _col("a", "Units Database")),
    ("Currency", {"Aggregation": {"Expression": _col("e", "Alpha_Code"), "Function": 3}}),
    ("Value", {"Measure": {"Expression": {"SourceRef": {"Source": "a"}}, "Property": "ConvertedValue"}}),
]


def _consulta_custos(moeda, modelo, restart=None):
    select = [dict(expr, Name=f"c{i}") for i, (_, expr) in enumerate(_CAMPOS_CUSTOS)]
    janela = {"Count": 30000}
    if restart:
        janela["RestartTokens"] = restart
    where = [
        {"Condition": {"In": {"Expressions": [_col("e", "Alpha_Code")], "Values": [_literal(f"'{moeda}'")]}}},
        {"Condition": {"Not": {"Expression": {"In": {"Expressions": [_col("a", "L3")], "Values": [
            _literal("'Fungicides sp'"), _literal("'Herbicides sp'"), _literal("'Insecticides sp'")]}}}}},
        {"Condition": {"In": {"Expressions": [_col("a", "Database Table")], "Values": [_literal("1L")]}}},
    ]
    return {"version": "1.0.0", "modelId": modelo["id"], "allowLongRunningQueries": True,
            "queries": [{"QueryId": "", "ApplicationContext": {"DatasetId": modelo["dbName"]},
                         "Query": {"Commands": [{"SemanticQueryDataShapeCommand": {
        "Query": {"Version": 2,
                  "From": [{"Name": "a", "Entity": "All_Forecasts", "Type": 0},
                           {"Name": "e", "Entity": "Exchange_Rates", "Type": 0}],
                  "Select": select, "Where": where},
        "Binding": {"Primary": {"Groupings": [{"Projections": list(range(len(select)))}]},
                    "DataReduction": {"DataVolume": 3, "Primary": {"Window": janela}},
                    "Version": 1},
        "ExecutionMetricsKind": 1}}]}}]}


def _decodificar_dsr(ds):
    """Descompacta o formato DSR do Power BI em lista de linhas."""
    dicionarios = ds.get("ValueDicts", {})
    linhas, esquema, anterior = [], None, None
    for ph in ds.get("PH", []):
        for linha in ph.get("DM0", []):
            if "S" in linha:
                esquema = linha["S"]
                anterior = [None] * len(esquema)
            repetidas = linha.get("R", 0)
            nulas = linha.get("\u00d8", 0)
            valores = iter(linha.get("C", []))
            atual = []
            for i, col in enumerate(esquema):
                if repetidas >> i & 1:
                    v = anterior[i]
                elif nulas >> i & 1:
                    v = None
                else:
                    v = linha[col["N"]] if col["N"] in linha else next(valores)
                    if "DN" in col and isinstance(v, int):
                        v = dicionarios[col["DN"]][v]
                atual.append(v)
            anterior = atual
            linhas.append(atual)
    return linhas


def _cluster_pbi(url_embed):
    """Extrai o clusterUrl (codificado em base64 no parâmetro config) da URL de embed."""
    config = parse_qs(urlparse(url_embed).query).get("config", [""])[0]
    try:
        return json.loads(base64.b64decode(config + "==="))["clusterUrl"].rstrip("/")
    except Exception:
        return "https://wabi-us-east2-redirect.analysis.windows.net"


CATEGORIAS_CUSTOS = ["Gross revenue", "Total costs", "Revenue less total costs"]
PAISES_CONSOLIDADOS = ["Brazil", "Argentina"]


def baixar_custos(item, auth):
    print(f"Baixando {item['nome']}...")
    r = requests.get(URL_PBI, params={"pageId": "AgriCostMargin", "tabId": item["tab"],
                                      "subtabId": "Data_table"}, auth=auth, timeout=TIMEOUT)
    r.raise_for_status()
    rel = r.json()["report"]
    if not rel.get("entitled"):
        raise RuntimeError(f"Sua conta não tem acesso ao painel Costs and Margins ({item['tab']}).")

    r = requests.get(_cluster_pbi(rel["url"]) + f"/explore/reports/{rel['reportId']}/modelsAndExploration",
                     params={"preferReadOnlySession": "true", "skipQueryData": "true"},
                     headers={"Authorization": "EmbedToken " + rel["token"]}, timeout=TIMEOUT)
    r.raise_for_status()
    meta = r.json()
    exp = meta["exploration"]
    url = exp["capacityUri"].rstrip("/") + "/query"
    cab = {"Authorization": "MWCToken " + exp["mwcToken"],
           "x-ms-workload-resource-moniker": meta["models"][0]["dbName"]}

    linhas, restart = [], None
    while True:
        r = requests.post(url, json=_consulta_custos(item["moeda"], meta["models"][0], restart),
                          headers=cab, timeout=TIMEOUT)
        r.raise_for_status()
        dados = r.json()["results"][0]["result"]["data"]
        ds = dados["dsr"]["DS"][0]
        linhas += _decodificar_dsr(ds)
        restart = ds.get("RT")
        print(f"  {len(linhas)} linhas...")
        if not restart:
            break

    longo = pd.DataFrame(linhas, columns=[n for n, _ in _CAMPOS_CUSTOS])
    longo["Value"] = pd.to_numeric(longo["Value"], errors="coerce")
    longo = longo.dropna(subset=["Value"]).drop_duplicates()
    desc = [c for c in longo.columns if c not in ("Year", "Value")]
    longo[desc] = longo[desc].fillna("")
    largo = (longo.pivot_table(index=desc, columns="Year", values="Value", aggfunc="first")
             .reset_index())
    largo.columns.name = None
    longo = longo[(longo["Item"] == "Total") & (longo["Unit_Type"] == "By area")
                  & longo["Category"].isin(CATEGORIAS_CUSTOS)].reset_index(drop=True)
    longo = _consolidar_paises(longo)
    longo = pd.concat([longo, _margem(longo)], ignore_index=True)
    return largo, longo


def _consolidar_paises(longo):
    """Para PAISES_CONSOLIDADOS, soma as regiões: Gross revenue e Revenue less total costs
    são somados e Total costs = Gross revenue - Revenue less total costs."""
    sel = longo["Geography"].isin(PAISES_CONSOLIDADOS)
    if not sel.any():
        return longo
    chaves = [c for c in longo.columns if c not in ("Region", "Category", "Value")]
    pais = (longo[sel & (longo["Category"] != "Total costs")]
            .pivot_table(index=chaves, columns="Category", values="Value", aggfunc="sum")
            .dropna(subset=["Gross revenue", "Revenue less total costs"]))
    pais["Total costs"] = pais["Gross revenue"] - pais["Revenue less total costs"]
    pais = (pais[CATEGORIAS_CUSTOS].stack().rename("Value").reset_index()
            .assign(Region="Total"))
    return pd.concat([longo[~sel], pais[longo.columns]], ignore_index=True)


def _margem(longo):
    """Margem % = Revenue less total costs / Gross revenue, por combinação de chaves."""
    chaves = [c for c in longo.columns if c not in ("Category", "Value")]
    receita = longo[longo["Category"] == "Gross revenue"].set_index(chaves)["Value"]
    resultado = longo[longo["Category"] == "Revenue less total costs"].set_index(chaves)["Value"]
    margem = (resultado / receita.where(receita != 0) * 100).dropna().rename("Value").reset_index()
    margem["Category"] = "Margin % (Revenue less total costs / Gross revenue)"
    margem["Units"] = "%"
    return margem[longo.columns]


def main():
    consultas = CONSULTAS
    if len(sys.argv) > 1:
        consultas = {int(a): f"Query {a}" for a in sys.argv[1:]}

    auth = credenciais()
    agora = datetime.now()
    abas, longos = {}, []

    for did, nome in DATASETS.items():
        largo, longo = baixar_dataset(did, nome, auth)
        print(f"  {nome}: {len(largo)} séries, {largo['Geography'].nunique()} geografias, "
              f"{len(longo)} observações")
        abas[(nome[:25] + "_longo")] = longo

    for qid, nome in consultas.items():
        largo, longo, _ = interpretar(baixar_consulta(qid, auth), nome)
        print(f"  {nome}: {len(largo)} séries, {len(longo)} observações")
        longos.append(longo)

    for item in CUSTOS:
        largo, longo = baixar_custos(item, auth)
        print(f"  {item['nome']}: {len(largo)} séries, {largo['Geography'].nunique()} geografias, "
              f"{len(longo)} observações")
        abas[(item["aba"] + "_longo")[:31]] = longo

    if longos:
        abas["Dados_formato_longo"] = pd.concat(longos, ignore_index=True)

    base = os.path.join(PASTA_SAIDA, f"{ARQUIVO_SAIDA}_{agora:%Y%m%d_%H%M}")
    arquivo = base + ".xlsx"
    print("\nGravando Excel (pode levar alguns minutos)...")
    with pd.ExcelWriter(arquivo, engine="openpyxl") as xw:
        for aba, df in abas.items():
            if len(df) > LIMITE_LINHAS_EXCEL:
                csv = f"{base}_{aba}.csv"
                df.to_csv(csv, index=False, encoding="utf-8-sig")
                print(f"  Aba {aba} excede o limite do Excel; salva em {csv}")
                continue
            df.to_excel(xw, sheet_name=aba, index=False)
    print(f"\nArquivo gerado: {arquivo}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"\nERRO: {e}")
        sys.exit(1)
