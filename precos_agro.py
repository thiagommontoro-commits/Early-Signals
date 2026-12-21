# -*- coding: utf-8 -*-
"""
precos_agro.py | Base de precos agro: CHICAGO/ICE (historico + curva futura) + CEPEA (mercado interno) + CAMBIO
================================================================================================================
SCRIPT UNICO DE PRECOS do Early Signals (roda no seu PC e no GitHub Actions, sem nenhum arquivo manual).

Fontes (valor publicado; a unica projecao e a do CEPEA, item 4, com cada premissa em colunas separadas):
  MERCADO EXTERNO
    1) CBOT Chicago / ICE NY / CME (via Yahoo Finance)                    -> download automatico
         - historico mensal do front month (media dos fechamentos diarios)
         - curva futura: ultimo preco de cada contrato negociado (ex.: ZSF27 ... ZSX29)
         - equivalente em R$ = conversao exata de unidade x cambio (coluna separada)
  MERCADO INTERNO (CEPEA)
    2) CEPEA/Esalq - indicadores diarios (soja Paranagua/Parana, milho, cafe, algodao, trigo, arroz, acucar, boi)
         -> AUTOMATICO: de cada pagina cepea.org.br/br/indicador/<produto>.aspx baixa a "Serie de precos"
            (.xls com o HISTORICO DIARIO COMPLETO) e le os ~15 pregoes da pagina. Tudo fica ACUMULADO
            na aba CEPEA_Diario (reserva se o download falhar) -> CEPEA_Mensal (media mensal).
            Precisa de curl_cffi (Cloudflare) e xlrd (.xls). (licenca CEPEA: CC BY-NC 4.0)
  CAMBIO
    3) PTAX media mensal (BCB SGS 3698) para o passado; Boletim Focus (mensal, depois anual) para o futuro
       - coluna Fonte_cambio indica a origem de cada linha.
  PROJECAO DO CEPEA (preco interno futuro)
    4) Preco CEPEA projetado = Fator de base x contrato futuro de Chicago x cambio Focus
         Fator de base = media mensal CEPEA / (Chicago front month x PTAX) no MESMO MES calendario observado
                         (safra/entressafra); sem esse mes -> mediana dos meses reais.

Saida: UM UNICO ARQUIVO, sempre com o mesmo nome (sobrescrito a cada execucao)
  - dados_precos/Precos_Agro.xlsx
       CEPEA_Proj_Mensal | CEPEA_Proj_Anual | CEPEA_Proj_Base | CEPEA_Proj_Fator
       Chicago_Curva | Chicago_Mensal | CEPEA_Diario | CEPEA_Mensal | Cambio | Fontes | Log
  - SEGUNDA COPIA (so no seu PC): <PASTA_COPIA_BASE>/<ano>/<MM - Mes>/BRA/Precos_Agro.xlsx
       Se a pasta nao existir (ex.: no GitHub), a copia e ignorada com um aviso; o arquivo original fica salvo.
  - O Early Signals (modulo_commodities.py) le as abas Chicago_Mensal e CEPEA_Mensal deste arquivo.

Autor: Global Reporting & Analytics - AGCO (Thiago Montoro)

Instalacao (uma vez, no .venv):
    pip install requests pandas openpyxl xlrd truststore curl_cffi
Uso:
    python precos_agro.py                      # tudo
    python precos_agro.py --sem-chicago        # pula Chicago/ICE (e, por consequencia, a projecao do CEPEA)
    python precos_agro.py --desde 2016-01      # muda o inicio do historico (padrao: 2020-01)
    python precos_agro.py --horizonte 2029     # ano final da projecao (padrao: 2028)
"""
from __future__ import annotations

import argparse
import io
import re
import shutil
import unicodedata
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import requests

try:
    import truststore
    truststore.inject_into_ssl()
    SSL_MODO = "truststore"
except ImportError:
    SSL_MODO = "certifi (instale 'truststore' se der erro de certificado)"

# ---------------------------------------------------------------------------
# CONFIGURACAO
# ---------------------------------------------------------------------------
PASTA = Path(__file__).resolve().parent
PASTA_DADOS = PASTA / "dados_precos"
PASTA_DADOS.mkdir(parents=True, exist_ok=True)
ARQ_EXCEL = PASTA_DADOS / "Precos_Agro.xlsx"          # unico arquivo gerado (sobrescrito a cada execucao)

# ---- Segunda copia: pasta ano/mes no SharePoint (sincronizado pelo OneDrive) - so existe no seu PC ----
PASTA_COPIA_BASE = Path(r"C:\Users\tm75667\OneDrive - AGCO Corp\Shortcuts\CENTER OF EXCELLENCE _ S&OP - Documentos\02. SA REPORTS\Industry\02 - Agribusiness data")
SUBPASTA_COPIA = "BRA"      # subpasta dentro da pasta do mes (deixe "" para salvar direto na pasta do mes)
MESES_PT = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
            "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]

INICIO_HISTORICO = pd.Timestamp(2020, 1, 1)           # inicio padrao do historico de Chicago e do fator de base

# ---- Chicago / ICE (Yahoo Finance) ----
# kg_unid: kg contidos na unidade de cotacao (bushel, libra-peso, cwt) - conversao exata padrao
BOLSA = {
    "SOJA":    {"raiz": "ZS", "suf": "CBT", "meses": "FHKNQUX", "bolsa": "CBOT Chicago", "unid": "US$/bu",
                "div": 100.0, "kg_unid": 27.2155, "kg_dest": 60, "dest": "R$/sc 60kg"},
    "MILHO":   {"raiz": "ZC", "suf": "CBT", "meses": "HKNUZ", "bolsa": "CBOT Chicago", "unid": "US$/bu",
                "div": 100.0, "kg_unid": 25.4012, "kg_dest": 60, "dest": "R$/sc 60kg"},
    "TRIGO":   {"raiz": "ZW", "suf": "CBT", "meses": "HKNUZ", "bolsa": "CBOT Chicago", "unid": "US$/bu",
                "div": 100.0, "kg_unid": 27.2155, "kg_dest": 60, "dest": "R$/sc 60kg"},
    "ARROZ":   {"raiz": "ZR", "suf": "CBT", "meses": "FHKNUX", "bolsa": "CBOT Chicago", "unid": "US$/cwt",
                "div": 1.0, "kg_unid": 45.3592, "kg_dest": 50, "dest": "R$/sc 50kg"},
    "FARELO":  {"raiz": "ZM", "suf": "CBT", "meses": "FHKNQUVZ", "bolsa": "CBOT Chicago", "unid": "US$/short ton",
                "div": 1.0, "kg_unid": 907.185, "kg_dest": 1000, "dest": "R$/t"},
    "OLEO_SOJA": {"raiz": "ZL", "suf": "CBT", "meses": "FHKNQUVZ", "bolsa": "CBOT Chicago", "unid": "US¢/lb",
                "div": 100.0, "kg_unid": 0.453592, "kg_dest": 1000, "dest": "R$/t"},
    "CAFE":    {"raiz": "KC", "suf": "NYB", "meses": "HKNUZ", "bolsa": "ICE Nova York", "unid": "US¢/lb",
                "div": 100.0, "kg_unid": 0.453592, "kg_dest": 60, "dest": "R$/sc 60kg"},
    "ALGODAO": {"raiz": "CT", "suf": "NYB", "meses": "HKNVZ", "bolsa": "ICE Nova York", "unid": "US¢/lb",
                "div": 100.0, "kg_unid": 0.453592, "kg_dest": 15, "dest": "R$/@ 15kg"},
    "ACUCAR":  {"raiz": "SB", "suf": "NYB", "meses": "HKNV", "bolsa": "ICE Nova York", "unid": "US¢/lb",
                "div": 100.0, "kg_unid": 0.453592, "kg_dest": 50, "dest": "R$/sc 50kg"},
    "BOI":     {"raiz": "LE", "suf": "CME", "meses": "GJMQVZ", "bolsa": "CME Chicago", "unid": "US¢/lb",
                "div": 100.0, "kg_unid": 0.453592, "kg_dest": 15, "dest": "R$/@ 15kg"},
}
ANOS_CURVA = 3              # contratos futuros de hoje ate +3 anos
ANO_FIM = 2028              # projecao do CEPEA ate dez deste ano
COD_MES = "FGHJKMNQUVXZ"

# ---- CEPEA: titulo do indicador -> produto ----
# (palavras que precisam aparecer TODAS no titulo, nome) - os mais especificos primeiro
CEPEA_MAPA = [(("PARANAGUA",), "SOJA Paranagua"), (("SOJA",), "SOJA Parana"), (("MILHO",), "MILHO"),
              (("ARABICA",), "CAFE Arabica"), (("ROBUSTA",), "CAFE Robusta"), (("CAFE",), "CAFE"),
              (("ALGODAO",), "ALGODAO"), (("TRIGO", "RIO GRANDE"), "TRIGO RS"), (("TRIGO",), "TRIGO PR"),
              (("ARROZ", "59%"), "ARROZ 59-62% RS"), (("ARROZ",), "ARROZ 58% RS"),
              (("BOI", "PRAZO"), "BOI GORDO a prazo SP"), (("BOI",), "BOI GORDO"), (("FEIJAO",), "FEIJAO"),
              (("ACUCAR", "SANTOS"), "ACUCAR Santos FOB"), (("ACUCAR",), "ACUCAR SP"), (("ETANOL",), "ETANOL")]

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0 Safari/537.36"}

LOG: list[dict] = []
FONTES: list[dict] = []


def log(status: str, msg: str) -> None:
    print(f"{datetime.now():%H:%M:%S} | {status:<5} | {msg}", flush=True)
    LOG.append({"Hora": f"{datetime.now():%H:%M:%S}", "Status": status, "Mensagem": msg})


def fonte(bloco: str, origem: str, detalhe: str) -> None:
    FONTES.append({"Bloco": bloco, "Fonte": origem, "Detalhe": detalhe})


def norm(txt) -> str:
    t = unicodedata.normalize("NFKD", str(txt))
    return "".join(c for c in t if not unicodedata.combining(c)).upper().strip()


def cepea_nome(texto: str, padrao: str = "") -> str:
    n = norm(texto)
    return next((prod for chaves, prod in CEPEA_MAPA if all(c in n for c in chaves)), padrao or texto)


def sessao() -> requests.Session:
    s = requests.Session()
    s.headers.update(UA)
    return s


def numero(s: pd.Series) -> pd.Series:
    if s.dtype.kind in "fi":
        return s.astype(float)
    t = s.astype(str).str.replace("R$", "", regex=False).str.replace("US$", "", regex=False).str.strip()
    br = t.str.contains(",", regex=False)
    t = t.where(~br, t.str.replace(".", "", regex=False).str.replace(",", ".", regex=False))
    return pd.to_numeric(t, errors="coerce")


# ===========================================================================
# 1) CAMBIO - PTAX (passado) + Focus (futuro)
# ===========================================================================
def bloco_cambio() -> tuple[pd.Series, dict, dict, pd.DataFrame]:
    s = sessao()
    ptax, focus_a, focus_m = pd.Series(dtype=float), {}, {}
    try:
        r = s.get("https://api.bcb.gov.br/dados/serie/bcdata.sgs.3698/dados",
                  params={"formato": "json", "dataInicial": "01/01/2015"}, timeout=40)
        d = pd.DataFrame(r.json())
        d["Mes"] = pd.to_datetime(d["data"], dayfirst=True).dt.to_period("M").dt.to_timestamp()
        ptax = pd.Series(pd.to_numeric(d["valor"]).values, index=d["Mes"]).sort_index()
        log("OK", f"Cambio: PTAX media mensal {len(ptax)} meses (ultimo {ptax.index[-1]:%m/%Y} = {ptax.iloc[-1]:.4f})")
        fonte("Cambio", "BCB SGS 3698", "PTAX venda - media mensal")
    except Exception as e:  # noqa: BLE001
        log("AVISO", f"Cambio: PTAX indisponivel ({type(e).__name__})")

    base_url = "https://olinda.bcb.gov.br/olinda/servico/Expectativas/versao/v1/odata/"
    filtro = ("?$top=400&$filter=Indicador%20eq%20'C%C3%A2mbio'%20and%20baseCalculo%20eq%200"
              "&$orderby=Data%20desc&$format=json&$select=Data,DataReferencia,Mediana")
    try:
        v = pd.DataFrame(s.get(base_url + "ExpectativasMercadoAnuais" + filtro, timeout=40).json()["value"])
        v = v[v["Data"] == v["Data"].max()]
        focus_a = {int(a): float(m) for a, m in zip(v["DataReferencia"], v["Mediana"])}
        log("OK", f"Cambio: Focus anual de {v['Data'].iloc[0]}: " +
            ", ".join(f"{a}: {m:.2f}" for a, m in sorted(focus_a.items())))
        fonte("Cambio", "BCB Focus - ExpectativasMercadoAnuais", f"publicacao {v['Data'].iloc[0]}")
    except Exception as e:  # noqa: BLE001
        log("AVISO", f"Cambio: Focus anual indisponivel ({type(e).__name__})")
    try:
        v = pd.DataFrame(s.get(base_url + "ExpectativaMercadoMensais" + filtro, timeout=40).json()["value"])
        v = v[v["Data"] == v["Data"].max()]
        for ref, med in zip(v["DataReferencia"], v["Mediana"]):
            mm, aa = str(ref).split("/")
            focus_m[f"{int(aa):04d}-{int(mm):02d}"] = float(med)
        log("OK", f"Cambio: Focus mensal {len(focus_m)} meses ({min(focus_m)} a {max(focus_m)}); "
                  f"meses seguintes usam o Focus anual do ano")
        fonte("Cambio", "Premissa", "Meses futuros sem Focus mensal usam o Focus anual (mediana, fim de ano) "
                                    "do proprio ano, sem interpolar; coluna Fonte_cambio indica a origem de cada linha.")
        fonte("Cambio", "BCB Focus - ExpectativaMercadoMensais", f"publicacao {v['Data'].iloc[0]}")
    except Exception as e:  # noqa: BLE001
        log("AVISO", f"Cambio: Focus mensal indisponivel ({type(e).__name__})")

    linhas = [{"Mes": m, "Cambio_R$/US$": v, "Tipo": "PTAX realizada (media mensal)"} for m, v in ptax.items()]
    linhas += [{"Mes": pd.Timestamp(k + "-01"), "Cambio_R$/US$": v, "Tipo": "Focus mensal (mediana)"}
               for k, v in sorted(focus_m.items())]
    linhas += [{"Mes": pd.Timestamp(a, 12, 1), "Cambio_R$/US$": v, "Tipo": "Focus anual (mediana, fim de ano)"}
               for a, v in sorted(focus_a.items())]
    return ptax, focus_m, focus_a, pd.DataFrame(linhas)


def cambio_do_mes(m: pd.Timestamp, ptax: pd.Series, focus_m: dict, focus_a: dict) -> tuple[float | None, str]:
    """So valor publicado do proprio mes: PTAX (passado), Focus mensal ou Focus anual."""
    if m in ptax.index:
        return float(ptax[m]), "PTAX"
    k = f"{m:%Y-%m}"
    if k in focus_m:
        return focus_m[k], "Focus mensal"
    if m.month == 12 and m.year in focus_a:
        return focus_a[m.year], "Focus anual"
    if m.year in focus_a:          # sem Focus mensal para o mes: Focus anual do ano (premissa)
        return focus_a[m.year], "Focus anual (premissa: valor do ano aplicado ao mes)"
    return None, ""


# ===========================================================================
# 2) CHICAGO / ICE - historico + curva futura
# ===========================================================================
def _yahoo(s: requests.Session, simbolo: str, rng: str, intervalo: str) -> dict | None:
    for host in ("query1", "query2"):
        try:
            r = s.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{simbolo}",
                      params={"range": rng, "interval": intervalo}, timeout=25)
            if r.status_code == 200:
                res = (r.json().get("chart") or {}).get("result")
                if res:
                    return res[0]
        except Exception:  # noqa: BLE001
            continue
    return None


def fator_rs(prod: str) -> float:
    """Multiplicador exato: (cotacao / div) [US$ por unidade] -> US$ por unidade de destino."""
    c = BOLSA[prod]
    return c["kg_dest"] / c["kg_unid"]


def _unid_bolsa(c: dict) -> str:
    return c["unid"].replace("¢", "$") if c["div"] == 100 and "¢" in c["unid"] else c["unid"]


def bloco_chicago(ptax, focus_m, focus_a, desde: pd.Timestamp) -> dict[str, pd.DataFrame]:
    s = sessao()
    hoje = date.today()
    hist_l, curva_l = [], []
    for prod, c in BOLSA.items():
        res = _yahoo(s, f"{c['raiz']}=F", "10y", "1d")
        if res and "timestamp" in res:
            ser = pd.Series(res["indicators"]["quote"][0].get("close") or [],
                            index=pd.to_datetime(res["timestamp"], unit="s"), dtype=float).dropna()
            ser = ser[ser > 0]
            ser.index = ser.index.to_period("M").to_timestamp()
            g = ser.groupby(level=0).agg(["mean", "count"])
            for m, row in g[g.index >= desde].iterrows():
                us = row["mean"] / c["div"]
                fx, fx_org = cambio_do_mes(m, ptax, focus_m, focus_a)
                hist_l.append({"Produto": prod, "Bolsa": c["bolsa"], "Ticker": f"{c['raiz']}=F (front month)",
                               "Mes": m, "Preco_bolsa": round(us, 4), "Unid_bolsa": _unid_bolsa(c),
                               "Pregoes_no_mes": int(row["count"]), "Cambio": fx, "Fonte_cambio": fx_org,
                               "Equivalente_R$": round(us * fator_rs(prod) * fx, 2) if fx else None,
                               "Unid_equivalente": c["dest"]})
            log("OK", f"Chicago: {prod:<9} historico {g.index.min():%m/%Y} a {g.index.max():%m/%Y}")
        else:
            log("AVISO", f"Chicago: {prod} sem historico")
        n = 0
        for ano in range(hoje.year, hoje.year + ANOS_CURVA + 1):
            for letra in c["meses"]:
                venc = pd.Timestamp(ano, COD_MES.index(letra) + 1, 1)
                if venc < pd.Timestamp(hoje.year, hoje.month, 1):
                    continue
                tk = f"{c['raiz']}{letra}{str(ano)[-2:]}"
                r = _yahoo(s, f"{tk}.{c['suf']}", "5d", "1d")
                if not r:
                    continue
                meta = r.get("meta", {})
                preco = meta.get("regularMarketPrice")
                dt = meta.get("regularMarketTime")
                if not preco:
                    continue
                us = float(preco) / c["div"]
                fx, fx_org = cambio_do_mes(venc, ptax, focus_m, focus_a)
                curva_l.append({"Produto": prod, "Bolsa": c["bolsa"], "Contrato": tk, "Vencimento": venc,
                                "Data_cotacao": pd.to_datetime(dt, unit="s").normalize() if dt else None,
                                "Preco_bolsa": round(us, 4), "Unid_bolsa": _unid_bolsa(c),
                                "Cambio_vencimento": fx, "Fonte_cambio": fx_org,
                                "Equivalente_R$": round(us * fator_rs(prod) * fx, 2) if fx else None,
                                "Unid_equivalente": c["dest"]})
                n += 1
        log("OK" if n else "AVISO", f"Chicago: {prod:<9} {n} contratos futuros negociados")
    fonte("Chicago/ICE/CME", "Yahoo Finance (chart API)",
          "front month: media mensal dos fechamentos; curva: ultimo preco de cada contrato. "
          "Equivalente R$ = preco x (kg destino / kg da unidade) x cambio do mes (PTAX ou Focus publicado).")
    return {"Chicago_Mensal": pd.DataFrame(hist_l), "Chicago_Curva": pd.DataFrame(curva_l)}


# ===========================================================================
# 3) CEPEA - leitura AUTOMATICA: de cada pagina de indicador baixa a "Serie de precos" (.xls com o
#    HISTORICO COMPLETO) e le os ~15 pregoes mostrados na pagina. O historico fica ACUMULADO
#    na aba CEPEA_Diario (reserva se o download falhar). Licenca CC BY-NC 4.0.
# ===========================================================================
CEPEA_AUTO = True
CEPEA_SSL_VERIFICAR = True              # se ainda der SSLError no CEPEA, troque para False (dados publicos, so leitura)
CEPEA_SERIES = True                     # baixa o historico completo ("Serie de precos") de cada indicador
CEPEA_URL = "https://www.cepea.org.br/br/indicador/{}.aspx"
_RE_CEPEA_SERIE = re.compile(r'href="([^"]*/indicador/series/[^"]+)"')
CEPEA_PAGINAS = ["soja", "milho", "trigo", "arroz", "cafe", "algodao", "acucar", "boi-gordo"]
# ultima coluna: "Valor US$" (maioria) ou "Prazo pgto. (dias)" (algodao, que nao tem US$)
_RE_CEPEA_CAB = re.compile(r"(?:Valor|Centavos) R\$\S*\s+Var\./Dia\s+Var\./M[eê]s\s+(Valor US\$\S*|Prazo pgto\. \(dias\))")
_RE_CEPEA_LIN = re.compile(r"(\d{2}/\d{2}/\d{4})\s+([\d.]+,\d+)\s+(-?[\d.]+,\d+)%\s+(-?[\d.]+,\d+)%\s+([\d.]+,\d+)")
_RE_CEPEA_TIT = [re.compile(r"M[eé]dia M[oó]vel"), re.compile(r"INDICADOR"), re.compile(r"Indicador(?= )"),
                 re.compile(r"PRE[CÇ]O M[EÉ]DIO"), re.compile(r"M[EÉ]DIA ")]


def _certificados_windows():
    """No Windows junta os certificados confiaveis (inclui o da rede AGCO) + certifi num .pem para o curl_cffi.
    Fora do Windows (ex.: GitHub) usa a verificacao padrao."""
    if not CEPEA_SSL_VERIFICAR:
        return False
    try:
        import ssl
        if not hasattr(ssl, "enum_certificates"):
            return True
        pems = []
        for loja in ("ROOT", "CA"):
            for cert, enc, _ in ssl.enum_certificates(loja):
                if enc == "x509_asn":
                    pems.append(ssl.DER_cert_to_PEM_cert(cert))
        try:
            import certifi
            pems.append(Path(certifi.where()).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
        if pems:
            arq = PASTA_DADOS / "ca_windows.pem"
            arq.write_text("\n".join(pems), encoding="utf-8")
            return str(arq)
    except Exception:  # noqa: BLE001
        pass
    return True


def _html_para_texto(html: str) -> str:
    from html.parser import HTMLParser

    class _P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.t, self.skip = [], 0

        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style"):
                self.skip += 1

        def handle_endtag(self, tag):
            if tag in ("script", "style") and self.skip:
                self.skip -= 1

        def handle_data(self, d):
            if not self.skip and d.strip():
                self.t.append(d.strip())

    p = _P()
    p.feed(html)
    return re.sub(r"\s+", " ", " ".join(p.t))


def _num_br(txt: str) -> float:
    return float(txt.replace(".", "").replace(",", "."))


def cepea_extrair_texto(texto: str, origem: str = "") -> pd.DataFrame:
    """Recebe o TEXTO de uma pagina de indicador do CEPEA e devolve os pregoes de cada tabela."""
    texto = re.sub(r"\s+", " ", texto.replace("\xa0", " "))
    blocos, ini = [], 0
    for h in _RE_CEPEA_CAB.finditer(texto):
        fim = texto.find("Fonte:", h.end())
        fim = len(texto) if fim < 0 else fim
        regs = _RE_CEPEA_LIN.findall(texto[h.end():fim])
        trecho = texto[ini:h.start()]
        k = trecho.rfind("Fonte:")                 # descarta tabelas intermediarias (ex.: semanal do arroz)
        if k >= 0:
            trecho = trecho[k + len("Fonte:"):]
        tem_us = h.group(1).startswith("Valor")
        titulo = ""
        for rx in _RE_CEPEA_TIT:
            ms = list(rx.finditer(trecho))
            if ms:
                titulo = trecho[ms[-1].start():].strip()
                break
        ini = fim
        if regs and not norm(titulo).startswith("MEDIA MOVEL"):   # ignora a media movel (so o indicador)
            blocos.append((titulo or origem, regs, tem_us))
    nomes = [cepea_nome(titulo) for titulo, _, _ in blocos]
    linhas = []
    for (titulo, regs, tem_us), nome in zip(blocos, nomes):
        if nomes.count(nome) > 1:                  # dois indicadores da mesma pagina -> usa o titulo completo
            nome = re.sub(r"\s+", " ", titulo).strip()
        for dt, vr, _vd, _vm, vu in regs:
            linhas.append({"Indicador": nome, "Data": pd.to_datetime(dt, format="%d/%m/%Y"),
                           "Valor_R$": _num_br(vr), "Valor_US$": _num_br(vu) if tem_us else None,
                           "Titulo_arquivo": titulo[:150], "Arquivo": origem})
    return pd.DataFrame(linhas)


def _cepea_ler_excel(conteudo: bytes) -> pd.DataFrame:
    """Le o .xls/.xlsx da 'Serie de precos' (o .xls do CEPEA tem um defeito de cabecalho que o xlrd ignora)."""
    if conteudo[:4] == b"\xd0\xcf\x11\xe0":
        import warnings
        import xlrd
        livro = xlrd.open_workbook(file_contents=conteudo, ignore_workbook_corruption=True)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return pd.read_excel(livro, header=None, dtype=str, engine="xlrd")
    return pd.read_excel(io.BytesIO(conteudo), header=None, dtype=str)


def cepea_tabela(bruto: pd.DataFrame, nome_arq: str, origem: str) -> pd.DataFrame | None:
    """Converte a planilha 'Serie de precos' (titulo nas 1as linhas, depois Data | R$ | US$)."""
    titulo = " ".join(x for x in bruto.head(4).fillna("").astype(str).values.ravel() if x.strip())
    hdr = next((i for i in range(min(15, len(bruto)))
                if any("DATA" in norm(x) for x in bruto.iloc[i].fillna(""))), None)
    if hdr is None:
        return None
    df = bruto.iloc[hdr + 1:].copy()
    df.columns = [norm(x) for x in bruto.iloc[hdr].fillna("")]
    c_dt = next(c for c in df.columns if "DATA" in c)
    c_rs = next((c for c in df.columns if "R$" in c or "REAL" in c or "VISTA R" in c), None)
    c_us = next((c for c in df.columns if "US$" in c or "DOLAR" in c), None)
    if c_rs is None:
        numcols = [c for c in df.columns if c != c_dt]
        c_rs = numcols[0] if numcols else None
        c_us = numcols[1] if len(numcols) > 1 else None
    dt = pd.to_datetime(df[c_dt], errors="coerce", dayfirst=True)
    return pd.DataFrame({"Indicador": cepea_nome(titulo, Path(nome_arq).stem), "Data": dt,
                         "Valor_R$": numero(df[c_rs].astype(str)),
                         "Valor_US$": numero(df[c_us].astype(str)) if c_us else None,
                         "Titulo_arquivo": titulo[:150], "Arquivo": origem}).dropna(subset=["Data", "Valor_R$"])


def cepea_automatico() -> pd.DataFrame:
    """Historico ja guardado na aba CEPEA_Diario do Excel + pregoes/series lidos agora das paginas do CEPEA."""
    partes = []
    if ARQ_EXCEL.exists():
        try:
            ant = pd.read_excel(ARQ_EXCEL, sheet_name="CEPEA_Diario")
            ant["Data"] = pd.to_datetime(ant["Data"], errors="coerce")
            ant = ant.dropna(subset=["Data", "Valor_R$"])
            if len(ant):
                ant["Indicador"] = [cepea_nome(f"{i} {t}", i)          # nomes antigos -> nomes atuais
                                    for i, t in zip(ant["Indicador"], ant["Titulo_arquivo"].fillna(""))]
                partes.append(ant)
                log("INFO", f"CEPEA: historico guardado no Excel {len(ant):,} linhas")
        except Exception:  # noqa: BLE001
            pass                                  # primeira execucao: a aba ainda nao existe
    if not CEPEA_AUTO:
        return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()
    try:
        # CEPEA fica atras do Cloudflare, que bloqueia (HTTP 403) a assinatura TLS do 'requests'
        from curl_cffi import requests as cffi_requests
        s = cffi_requests.Session(impersonate="chrome")
    except ImportError:
        log("INFO", "CEPEA: instale 'curl_cffi' (pip install curl_cffi) se der HTTP 403 (Cloudflare)")
        s = sessao()
    novos, usadas, series = [], [], []
    ssl_verify = _certificados_windows()
    if ssl_verify is False:
        import urllib3
        urllib3.disable_warnings()
        log("INFO", "CEPEA: verificacao SSL desligada (CEPEA_SSL_VERIFICAR = False)")
    for slug in CEPEA_PAGINAS:
        url = CEPEA_URL.format(slug)
        df = pd.DataFrame()
        html = ""
        for _ in range(2):
            try:
                r = s.get(url, timeout=40, verify=ssl_verify)
                if r.status_code == 200:
                    html = r.text
                    df = cepea_extrair_texto(_html_para_texto(html), f"{url} ({datetime.now():%d/%m/%Y})")
                    break
                log("AVISO", f"CEPEA: {slug}: HTTP {r.status_code}")
            except Exception as e:  # noqa: BLE001
                log("AVISO", f"CEPEA: {slug}: falha de rede ({type(e).__name__}: {str(e)[:160]})")
        n_antes = len(series)
        for link in (sorted(set(_RE_CEPEA_SERIE.findall(html))) if CEPEA_SERIES else []):
            try:
                r = s.get(link, timeout=90, verify=ssl_verify)
                t = cepea_tabela(_cepea_ler_excel(r.content), slug, link) if r.status_code == 200 else None
            except Exception as e:  # noqa: BLE001
                log("AVISO", f"CEPEA: serie {link}: falhou ({type(e).__name__})")
                continue
            if t is None or t.empty:
                log("AVISO", f"CEPEA: serie {link}: HTTP {r.status_code} / sem dados")
                continue
            log("OK", f"CEPEA: {t['Indicador'].iloc[0]:<22} historico {len(t):,} dias | "
                      f"{t['Data'].min():%d/%m/%Y} a {t['Data'].max():%d/%m/%Y}")
            series.append(t)
        if df.empty:
            if len(series) == n_antes:
                log("AVISO", f"CEPEA: {slug}: nenhum dado lido da pagina (o site pode ter mudado ou bloqueado)")
            continue
        if len(series) == n_antes:              # sem serie historica: mostra o que veio da pagina
            for ind, g in df.groupby("Indicador"):
                log("OK", f"CEPEA: {ind[:45]:<45} {len(g)} pregoes lidos | "
                          f"{g['Data'].min():%d/%m/%Y} a {g['Data'].max():%d/%m/%Y}")
        novos.append(df)
        usadas.append(url)
    if novos:
        partes.append(pd.concat(novos, ignore_index=True))
        fonte("CEPEA/Esalq (automatico)", "Paginas publicas cepea.org.br/br/indicador/ (licenca CC BY-NC 4.0)",
              "ultimos ~15 pregoes de cada pagina, acumulados na aba CEPEA_Diario: " + ", ".join(usadas))
    if series:
        partes.append(pd.concat(series, ignore_index=True))      # por ultimo: prevalece
        fonte("CEPEA/Esalq (Serie de precos)", "cepea.org.br/br/indicador/series/ (licenca CC BY-NC 4.0)",
              "historico diario completo: " + ", ".join(t["Arquivo"].iloc[0] for t in series))
    if not partes:
        return pd.DataFrame()
    d = pd.concat(partes, ignore_index=True)
    return d.drop_duplicates(["Indicador", "Data"], keep="last")


def bloco_cepea() -> dict[str, pd.DataFrame]:
    d = cepea_automatico()
    if d is None or d.empty:
        log("AVISO", "CEPEA: nenhum dado (download falhou e nao ha historico salvo)")
        return {}
    d = d.sort_values(["Indicador", "Data"])
    d["Mes"] = d["Data"].dt.to_period("M").dt.to_timestamp()
    m = (d.groupby(["Indicador", "Mes"]).agg(Media_R=("Valor_R$", "mean"), Media_US=("Valor_US$", "mean"),
                                              Dias=("Valor_R$", "size")).reset_index()
         .rename(columns={"Media_R": "Media_mensal_R$", "Media_US": "Media_mensal_US$"}))
    return {"CEPEA_Diario": d.drop(columns="Mes"), "CEPEA_Mensal": m}


# ===========================================================================
# 4) CEPEA - PROJECAO DE PRECOS FUTUROS (Chicago futuro x cambio Focus x fator de base)
# ===========================================================================
TIPO_WIDE: dict = {}
# indicador CEPEA -> (produto em BOLSA, kg da unidade do indicador, multiplicador, unidade do indicador)
CEPEA_REF = {
    "SOJA Paranagua":  ("SOJA", 60, 1, "R$/sc 60kg"),
    "SOJA Parana":     ("SOJA", 60, 1, "R$/sc 60kg"),
    "MILHO":           ("MILHO", 60, 1, "R$/sc 60kg"),
    "TRIGO PR":        ("TRIGO", 1000, 1, "R$/t"),
    "TRIGO RS":        ("TRIGO", 1000, 1, "R$/t"),
    "CAFE Arabica":    ("CAFE", 60, 1, "R$/sc 60kg"),
    "ALGODAO":         ("ALGODAO", 0.453592, 100, "R$ centavos/libra-peso"),
    "ARROZ 58% RS":    ("ARROZ", 50, 1, "R$/sc 50kg"),
    "ARROZ 59-62% RS": ("ARROZ", 50, 1, "R$/sc 50kg"),
    "BOI GORDO":       ("BOI", 15, 1, "R$/@ 15kg"),
    "ACUCAR SP":       ("ACUCAR", 50, 1, "R$/sc 50kg"),
}


def bloco_cepea_projecao(cepea_mensal: pd.DataFrame, chic_hist: pd.DataFrame, chic_curva: pd.DataFrame,
                         ptax: pd.Series, focus_m: dict, focus_a: dict, desde: pd.Timestamp,
                         ano_fim: int) -> dict[str, pd.DataFrame]:
    """Preco CEPEA por mes, de "desde" a dez/ano_fim:
       Real (CEPEA)   -> media mensal publicada pelo CEPEA
       Projecao       -> fator de base x contrato futuro de Chicago x cambio Focus
       Fator de base  = media mensal CEPEA / (Chicago front month x PTAX x conversao de unidade) nos meses reais;
                        usa o MESMO MES calendario observado (safra/entressafra); se nao houver, a mediana.
    """
    if cepea_mensal is None or len(cepea_mensal) == 0:
        log("AVISO", "CEPEA projecao: sem dados do CEPEA")
        return {}
    if chic_hist is None or chic_curva is None or len(chic_hist) == 0 or len(chic_curva) == 0:
        log("AVISO", "CEPEA projecao: sem historico/curva de Chicago (Yahoo indisponivel ou --sem-chicago)")
        return {}
    hoje = date.today()
    mes_atual = pd.Timestamp(hoje.year, hoje.month, 1)
    meses = pd.date_range(desde, f"{ano_fim}-12-01", freq="MS")
    linhas, fatores = [], []
    for ind, g in cepea_mensal.groupby("Indicador"):
        cfg = CEPEA_REF.get(ind)
        if cfg is None or cfg[0] not in BOLSA:
            log("INFO", f"CEPEA projecao: '{str(ind)[:45]}' sem bolsa de referencia -> so historico real")
            continue
        prod, kg_dest, mult, unid = cfg
        raiz = BOLSA[prod]["raiz"]
        fr = kg_dest / BOLSA[prod]["kg_unid"] * mult
        y = g.set_index("Mes")["Media_mensal_R$"].dropna().sort_index()
        dias = g.set_index("Mes")["Dias"]
        h = chic_hist[chic_hist["Produto"] == prod].set_index("Mes")["Preco_bolsa"]
        cv = chic_curva[chic_curva["Produto"] == prod].sort_values("Vencimento")
        if h.empty or cv.empty:
            log("AVISO", f"CEPEA projecao: {ind}: sem Chicago ({prod}) -> sem projecao")
            continue

        def ref(m):
            """(R$ equivalente com fator 1, referencia, preco bolsa, cambio, fonte do cambio)"""
            if m < mes_atual:
                if m not in h.index:
                    return None
                fx, org = cambio_do_mes(m, ptax, {}, {})          # passado: so PTAX realizada
                if not fx:
                    return None
                return h[m] * fr * fx, f"{raiz}=F front month (media mensal)", h[m], fx, org
            prox = cv[cv["Vencimento"] >= m]
            if prox.empty:
                return None
            fx, org = cambio_do_mes(m, pd.Series(dtype=float), focus_m, focus_a)   # futuro: Focus
            if not fx:
                return None
            p = float(prox["Preco_bolsa"].iloc[0])
            return p * fr * fx, prox["Contrato"].iloc[0], p, fx, org

        ratios = {}
        for m, v in y.items():
            if m >= mes_atual or v <= 0:
                continue
            r = ref(m)
            if r and r[0] > 0:
                ratios[m] = v / r[0]
        med = float(pd.Series(ratios).median()) if ratios else None
        for m, rt in ratios.items():
            fatores.append({"Indicador": ind, "Mes_real": m, "Preco_CEPEA": round(float(y[m]), 2),
                            "Fator_base": round(rt, 5)})

        def fator(m):
            mesmos = [k for k in ratios if k.month == m.month]
            if mesmos:
                k = max(mesmos)
                return ratios[k], f"mesmo mes observado ({k:%m/%Y})"
            if med is not None:
                return med, f"mediana de {len(ratios)} meses reais"
            return None, ""

        for m in meses:
            base = {"Indicador": ind, "Unidade": unid, "Mes": m, "Ano": m.year,
                    "Dias_CEPEA": int(dias[m]) if m in dias.index else None}
            if m in y.index and m <= mes_atual:
                r = ref(m) if m < mes_atual else None
                linhas.append({**base, "Preco": round(float(y[m]), 2),
                               "Tipo": "Real (CEPEA)" if m < mes_atual else "Real parcial (CEPEA, mes em curso)",
                               "Referencia_bolsa": r[1] if r else "", "Preco_bolsa": round(r[2], 4) if r else None,
                               "Cambio": r[3] if r else None, "Fonte_cambio": r[4] if r else "",
                               "Fator_base": round(ratios[m], 5) if m in ratios else None,
                               "Origem_fator": "observado no mes" if m in ratios else ""})
                continue
            if m < mes_atual:
                linhas.append({**base, "Preco": None, "Tipo": "Sem dado", "Referencia_bolsa": "", "Preco_bolsa": None,
                               "Cambio": None, "Fonte_cambio": "", "Fator_base": None,
                               "Origem_fator": "CEPEA sem dado no mes"})
                continue
            f, fo = fator(m)
            r = ref(m)
            if r and f:
                linhas.append({**base, "Preco": round(r[0] * f, 2), "Tipo": "Projecao",
                               "Referencia_bolsa": r[1], "Preco_bolsa": round(r[2], 4), "Cambio": r[3],
                               "Fonte_cambio": r[4], "Fator_base": round(f, 5), "Origem_fator": fo})
            else:
                motivo = ("sem mes real para calcular o fator de base" if f is None else
                          "sem contrato futuro negociado ou sem cambio Focus publicado para o mes")
                linhas.append({**base, "Preco": None, "Tipo": "Sem dado", "Referencia_bolsa": "", "Preco_bolsa": None,
                               "Cambio": None, "Fonte_cambio": "", "Fator_base": None, "Origem_fator": motivo})
    df = pd.DataFrame(linhas)
    if df.empty:
        return {}
    for ind, g in df.groupby("Indicador"):
        c = g["Tipo"].value_counts()
        log("OK", f"CEPEA projecao: {ind:<18} real {c.get('Real (CEPEA)', 0)} | projecao {c.get('Projecao', 0)} "
                  f"| vazio {c.get('Sem dado', 0)}")
    idx_cols = ["Indicador", "Unidade"]
    wide = df.pivot_table(index=idx_cols, columns="Mes", values="Preco", aggfunc="first").reindex(columns=meses)
    tipo = (df.pivot_table(index=idx_cols, columns="Mes", values="Tipo", aggfunc="first")
            .reindex(index=wide.index, columns=meses))
    TIPO_WIDE.clear()
    TIPO_WIDE.update({"tipos": tipo.values.tolist(), "n_idx": len(idx_cols)})
    wide.columns = [m.strftime("%m/%Y") for m in meses]
    anual = (df.dropna(subset=["Preco"]).groupby(idx_cols + ["Ano"])
             .agg(Media=("Preco", "mean"), Meses=("Preco", "size"))
             .reset_index())
    anual_w = anual.pivot_table(index=idx_cols, columns="Ano", values=["Media", "Meses"], aggfunc="first")
    anual_w.columns = [f"{a} {'media' if k == 'Media' else 'n meses'}" for k, a in anual_w.columns]
    anual_w = anual_w[sorted(anual_w.columns, key=lambda c: (c.split()[0], c))]
    fonte("CEPEA projecao", "Calculo sobre CEPEA + Chicago + cambio Focus",
          "Preco projetado = fator de base x contrato futuro de Chicago x cambio Focus do mes. "
          "Fator de base = media mensal CEPEA / (Chicago front month x PTAX x conversao de unidade) no mes real "
          f"(desde {desde:%m/%Y}); mesmo mes calendario observado, ou mediana.")
    return {"CEPEA_Proj_Mensal": wide.reset_index(), "CEPEA_Proj_Anual": anual_w.reset_index(),
            "CEPEA_Proj_Base": df, "CEPEA_Proj_Fator": pd.DataFrame(fatores)}


# ===========================================================================
# 5) EXCEL
# ===========================================================================
def gerar_excel(abas: dict[str, pd.DataFrame]) -> Path:
    from openpyxl import load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    arq = ARQ_EXCEL
    ordem = ["CEPEA_Proj_Mensal", "CEPEA_Proj_Anual", "CEPEA_Proj_Base", "CEPEA_Proj_Fator",
             "Chicago_Curva", "Chicago_Mensal", "CEPEA_Diario", "CEPEA_Mensal", "Cambio"]
    abas = {k: abas[k] for k in ordem + [k for k in abas if k not in ordem]
            if k in abas and abas[k] is not None and len(abas[k])}
    abas["Fontes"] = pd.DataFrame(FONTES + [{"Bloco": "Regra", "Fonte": "",
                                             "Detalhe": "Somente valores publicados. Celula vazia = valor nao publicado. "
                                                        "Unica conta: conversao exata de unidade e moeda em colunas separadas."}])
    abas["Log"] = pd.DataFrame(LOG)
    tmp = arq.with_name("~tmp_" + arq.name)
    with pd.ExcelWriter(tmp, engine="openpyxl") as w:
        for nome, df in abas.items():
            df.to_excel(w, sheet_name=nome[:31], index=False)
    wb = load_workbook(tmp)
    for ws in wb.worksheets:
        for cel in ws[1]:
            cel.font = Font(bold=True, color="FFFFFF")
            cel.fill = PatternFill("solid", fgColor="C8102E")
            cel.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.freeze_panes = {"CEPEA_Proj_Mensal": "C2", "CEPEA_Proj_Anual": "C2"}.get(ws.title, "A2")
        ws.auto_filter.ref = ws.dimensions
        for i in range(1, ws.max_column + 1):
            ws.column_dimensions[get_column_letter(i)].width = (10 if (ws.title == "CEPEA_Proj_Mensal" and i > 2) else 16)
        for row in ws.iter_rows(min_row=2):
            for cel in row:
                if isinstance(cel.value, datetime):
                    cel.number_format = ("dd/mm/yyyy" if ws.title == "CEPEA_Diario" and
                                         ws.cell(1, cel.column).value == "Data" else "mm/yyyy")
                elif isinstance(cel.value, float):
                    cel.number_format = "#,##0.00##"
    if "CEPEA_Proj_Mensal" in wb.sheetnames and TIPO_WIDE.get("tipos"):
        ws = wb["CEPEA_Proj_Mensal"]
        cores = {"Real (CEPEA)": "F2F2F2", "Real parcial (CEPEA, mes em curso)": "FFF2CC", "Projecao": "FDE8EB"}
        n0 = TIPO_WIDE["n_idx"]
        for i, linha in enumerate(TIPO_WIDE["tipos"], 2):
            for j, tp in enumerate(linha, n0 + 1):
                if tp in cores:
                    ws.cell(i, j).fill = PatternFill("solid", fgColor=cores[tp])
        r = ws.max_row + 2
        ws.cell(r, 1, "Cinza = preco real CEPEA (media mensal) | Amarelo = mes em curso (media parcial) | "
                      "Vermelho = projecao (Chicago futuro x cambio Focus x fator de base) | Vazio = sem dado (ver CEPEA_Proj_Base)")
    wb.save(tmp)
    try:
        tmp.replace(arq)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Nao consegui salvar {arq.name}: o arquivo esta aberto no Excel. Feche e rode de novo.")
    log("OK", f"Excel: {arq}")
    return arq


# ===========================================================================
# 5b) SEGUNDA COPIA - pasta <ano>/<MM - Mes> no SharePoint (sincronizado pelo OneDrive) - so no seu PC
# ===========================================================================
def copiar_para_pasta_mes(origem: Path) -> None:
    """Copia o Excel para <PASTA_COPIA_BASE>/<ano>/<MM - Mes>/<SUBPASTA_COPIA>. Se falhar, o original continua salvo."""
    hoje = date.today()
    try:
        if not PASTA_COPIA_BASE.exists():
            log("INFO", "Copia mensal: pasta do OneDrive nao encontrada (normal no GitHub) -> copia ignorada.")
            return
        pasta_ano = PASTA_COPIA_BASE / str(hoje.year)
        prefixo = f"{hoje.month:02d}"
        existentes = ([p for p in pasta_ano.iterdir() if p.is_dir() and p.name.startswith(prefixo)]
                      if pasta_ano.exists() else [])
        pasta_mes = existentes[0] if existentes else pasta_ano / f"{prefixo} - {MESES_PT[hoje.month - 1]}"
        if SUBPASTA_COPIA:
            subs = ([p for p in pasta_mes.iterdir() if p.is_dir() and p.name.upper() == SUBPASTA_COPIA.upper()]
                    if pasta_mes.exists() else [])
            pasta_mes = subs[0] if subs else pasta_mes / SUBPASTA_COPIA
        pasta_mes.mkdir(parents=True, exist_ok=True)
        destino = pasta_mes / origem.name
        tmp = pasta_mes / ("~tmp_" + origem.name)
        shutil.copy2(origem, tmp)
        tmp.replace(destino)
        log("OK", f"Copia mensal: {destino}")
    except Exception as e:  # noqa: BLE001
        log("AVISO", f"Copia mensal falhou ({type(e).__name__}: {e}). O arquivo original foi mantido.")


# ===========================================================================
# MAIN
# ===========================================================================
def main() -> None:
    ap = argparse.ArgumentParser(description="Precos agro: Chicago/ICE + CEPEA + cambio")
    ap.add_argument("--desde", default=None, help=f"mes inicial AAAA-MM (padrao: {INICIO_HISTORICO:%Y-%m})")
    ap.add_argument("--sem-chicago", action="store_true")
    ap.add_argument("--horizonte", type=int, default=ANO_FIM, help=f"ano final da projecao do CEPEA (padrao: {ANO_FIM})")
    args = ap.parse_args()
    args.desde = pd.Timestamp(args.desde + "-01") if args.desde else INICIO_HISTORICO

    print("=" * 90)
    print(f" PRECOS AGRO | CHICAGO/ICE + CEPEA + CAMBIO | {args.desde:%m/%Y} a dez/{args.horizonte} | SSL: {SSL_MODO}")
    print("=" * 90)
    abas: dict[str, pd.DataFrame] = {}
    ptax, focus_m, focus_a, cambio = bloco_cambio()
    if not args.sem_chicago:
        abas.update(bloco_chicago(ptax, focus_m, focus_a, args.desde))
    abas.update(bloco_cepea())
    if not args.sem_chicago:
        abas.update(bloco_cepea_projecao(abas.get("CEPEA_Mensal"), abas.get("Chicago_Mensal", pd.DataFrame()),
                                         abas.get("Chicago_Curva", pd.DataFrame()), ptax, focus_m, focus_a,
                                         args.desde, args.horizonte))
    abas["Cambio"] = cambio[cambio["Mes"] >= args.desde].sort_values(["Mes", "Tipo"]) if len(cambio) else cambio
    arq_gerado = gerar_excel(abas)
    copiar_para_pasta_mes(arq_gerado)       # segunda copia: <base>/<ano>/<MM - Mes>/ (so no seu PC)
    print("=" * 90)
    print(f" PRONTO. Arquivo unico: {ARQ_EXCEL}")
    print("=" * 90)


if __name__ == "__main__":
    main()
