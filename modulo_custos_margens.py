# -*- coding: utf-8 -*-
"""
modulo_custos_margens.py  —  Aba "Custos & Margens" do Early Signals (S&P Global)
================================================================================
VERSÃO 3 — virada de ano segura:
  • O "ano de referência" (KPIs, ranking e comparação com o ano anterior) deixa de ser
    o ano do calendário: passa a ser o ANO MAIS RECENTE COM DADOS, até o ano atual.
    Ex.: em jan/2027, se a S&P ainda não publicou 2027, a aba mostra 2026 vs 2025
    (em vez de ficar vazia). Quando 2027 entrar na base, passa sozinha para 2027 vs 2026.
  • Para fixar manualmente: variável de ambiente CM_ANO_REFERENCIA=2026 (no .yml ou no .env).
  • A janela de anos exibidos acompanha o ano de referência.
VERSÃO 2 — adaptada ao novo sp_global_agriculture.py:
  • Métricas: Receita bruta, Custos operacionais (Variable expenses da S&P),
    Margem bruta (Revenue less variable expenses) e Margem bruta %.
  • Estados/regiões ABERTOS (sem consolidação por país): o filtro "Estado/Região"
    mostra cada região, e o ranking compara as regiões do país escolhido.

O que faz:
  1) Baixa "Costs and Margins > Production economics (USD) - Crops" do S&P Connect
     usando o seu sp_global_agriculture.py (mesma consulta da aba ProdEcon_USD_longo).
  2) Salva uma cópia em data/custos_margens_latest.csv (se a S&P falhar, usa a última cópia).
  3) Insere a aba "Custos & Margens" no index.html já gerado pelo gerador_dashboard_early_signals.py.

Credenciais (PAT do S&P Connect):
  - No GitHub: secrets SPG_USER e SPG_PASS.
  - No seu PC: arquivo .env (SPG_USER=... / SPG_PASS=...).

Rodar manualmente (depois do gerador):
    python modulo_custos_margens.py
"""
import os
import re
import sys
import json
import datetime
from pathlib import Path

import pandas as pd

PASTA = Path(__file__).resolve().parent
CACHE_CSV = PASTA / "data" / "custos_margens_latest.csv"
INDEX_HTML = PASTA / "index.html"

ANOS_ANTES = 6          # anos de histórico exibidos antes do ano atual
ANOS_DEPOIS = 5         # anos de projeção exibidos depois do ano atual
PADRAO_PAIS = "Brazil"
PADRAO_CULTURA = "Soybeans"
PADRAO_REGIAO = {"Brazil": "Mato Grosso", "Argentina": "Buenos Aires", "United States": "Iowa"}
# v3: ano de referência = ano mais recente (até o ano atual) em que pelo menos esta fração
# das séries tem margem calculada. Evita escolher um ano com poucos estados preenchidos.
COBERTURA_MINIMA_ANO = 0.5

# Nome da categoria no novo script -> código curto usado no HTML.
# (aceita também o nome original da S&P, caso a base venha sem o renome)
CATEGORIAS = {
    "Gross revenue": "GR",
    "Operating Costs": "OC",
    "Variable expenses": "OC",
    "Gross Margin": "GM",
    "Revenue less variable expenses": "GM",
    "Margin % (Gross Margin / Gross revenue)": "MG",
}
CODIGO_MARGEM = "MG"

INICIO_MARCA = "<!--CUSTOS_MARGENS_INICIO-->"
FIM_MARCA = "<!--CUSTOS_MARGENS_FIM-->"


# -----------------------------------------------------------------------------
# 1) Dados
# -----------------------------------------------------------------------------
def baixar_sp():
    """Baixa da S&P usando o sp_global_agriculture.py. Retorna DataFrame longo ou None."""
    try:
        import sp_global_agriculture as sp
    except Exception as e:
        print(f"   ⚠ sp_global_agriculture.py não encontrado/importável: {e}")
        return None
    sp._carregar_env(os.path.join(sp.PASTA_PROJETO, ".env"))
    usuario, senha = os.environ.get("SPG_USER"), os.environ.get("SPG_PASS")
    if not usuario or not senha:
        print("   ⚠ SPG_USER/SPG_PASS não definidos — usando a última cópia salva.")
        return None
    try:
        _, longo = sp.baixar_custos(sp.CUSTOS[0], (usuario, senha))
        return longo
    except Exception as e:
        print(f"   ⚠ Falha ao baixar da S&P ({str(e)[:200]}) — usando a última cópia salva.")
        return None


def obter_dados():
    """(DataFrame, origem, data_da_base)"""
    df = baixar_sp()
    if df is not None and not df.empty:
        CACHE_CSV.parent.mkdir(exist_ok=True)
        df.to_csv(CACHE_CSV, index=False, encoding="utf-8-sig")
        print(f"   ✅ S&P: {len(df)} linhas baixadas e salvas em {CACHE_CSV.name}")
        return df, "S&P Global (atualizado nesta execução)", datetime.date.today()
    if CACHE_CSV.exists():
        df = pd.read_csv(CACHE_CSV, encoding="utf-8-sig")
        data = datetime.date.fromtimestamp(CACHE_CSV.stat().st_mtime)
        print(f"   ↩ Usando cópia salva: {len(df)} linhas")
        return df, "S&P Global (última cópia salva)", data
    return None, None, None


def _ano(v):
    """Aceita 2026, '2026', 2026.0, '2026-01-01', '2026F' e datas do Power BI em milissegundos."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, (int, float)):
        n = float(v)
        if 1900 <= n <= 2100:
            return int(n)
        if n > 1e11:          # epoch em milissegundos (formato de data do Power BI)
            return pd.Timestamp(int(n), unit="ms").year
        if n > 1e8:           # epoch em segundos
            return pd.Timestamp(int(n), unit="s").year
        return None
    s = str(v).strip()
    if re.fullmatch(r"\d{11,}(\.0+)?", s):
        return _ano(float(s))
    m = re.search(r"(19|20)\d{2}", s)
    return int(m.group(0)) if m else None


def _ano_referencia(df):
    """
    v3: ano usado nos KPIs, no ranking e na comparação "vs ano anterior".
    1) CM_ANO_REFERENCIA (se definida) manda.
    2) Senão: ano mais recente <= ano atual em que >= COBERTURA_MINIMA_ANO das séries
       (país|região|cultura) têm Gross revenue.
    3) Se nada atender, usa o ano atual (comportamento antigo).
    """
    hoje = datetime.date.today().year
    fixo = str(os.environ.get("CM_ANO_REFERENCIA", "")).strip()
    if fixo.isdigit():
        print(f"   📌 Ano de referência fixado por CM_ANO_REFERENCIA: {fixo}")
        return int(fixo)
    receita = df[(df["Cod"] == "GR") & (df["Year"] <= hoje)]
    if receita.empty:
        return hoje
    chaves = ["Geography", "Region", "Commodity"]
    total = receita[chaves].drop_duplicates().shape[0]
    por_ano = receita.groupby("Year")[chaves].apply(lambda x: x.drop_duplicates().shape[0])
    for ano in sorted(por_ano.index, reverse=True):
        if total and por_ano[ano] / total >= COBERTURA_MINIMA_ANO:
            if ano != hoje:
                print(f"   📅 {hoje} ainda sem dados suficientes na S&P — usando {ano} como ano de referência "
                      f"({por_ano[ano]}/{total} séries).")
            return int(ano)
    return hoje


def preparar(df):
    """Reduz para o que a aba usa e codifica em listas compactas para o HTML."""
    df = df.copy()
    print(f"   🔎 Diagnóstico: {len(df)} linhas | Year ex.: {df['Year'].dropna().astype(str).unique()[:5].tolist()}")
    print(f"   🔎 Category: {df['Category'].dropna().astype(str).unique()[:8].tolist()}")
    df["Year"] = df["Year"].map(_ano)
    df["Value"] = pd.to_numeric(df["Value"], errors="coerce")
    df = df.dropna(subset=["Year", "Value"])
    df["Year"] = df["Year"].astype(int)
    norm = {k.strip().lower(): v for k, v in CATEGORIAS.items()}
    df["Cod"] = df["Category"].astype(str).str.strip().str.lower().map(norm)
    df = df.dropna(subset=["Cod"])
    for c in ("Geography", "Commodity"):
        df[c] = df[c].fillna("").astype(str)
    df["Region"] = df["Region"].fillna("").astype(str).str.strip().replace("", "Total")
    ano = _ano_referencia(df)
    df = df[(df["Year"] >= ano - ANOS_ANTES) & (df["Year"] <= ano + ANOS_DEPOIS)]
    print(f"   🔎 Após filtros (anos {ano - ANOS_ANTES}-{ano + ANOS_DEPOIS} e categorias): {len(df)} linhas")
    if df.empty:
        return None
    for c in ("Units", "Currency"):
        df[c] = df[c].fillna("").astype(str)

    geos = sorted(df["Geography"].unique())
    regs = sorted(df["Region"].unique())
    coms = sorted(df["Commodity"].unique())
    gi, ri, ci = ({v: i for i, v in enumerate(x)} for x in (geos, regs, coms))
    serie = {}
    for r in df.itertuples(index=False):
        chave = f"{gi[r.Geography]}|{ri[r.Region]}|{ci[r.Commodity]}"
        s = serie.setdefault(chave, {"u": "", "d": {}})
        if r.Cod != CODIGO_MARGEM and r.Units:
            s["u"] = r.Units
        s["d"].setdefault(str(r.Year), {})[r.Cod] = round(float(r.Value), 2)
    # margem % calculada se não vier pronta
    for s in serie.values():
        for d in s["d"].values():
            if "MG" not in d and d.get("GM") is not None and d.get("GR"):
                d["MG"] = round(d["GM"] / d["GR"] * 100, 2)
    print(f"   📅 Ano de referência da aba: {ano} (comparação com {ano - 1})")
    return {"geos": geos, "regs": regs, "coms": coms, "series": serie, "ano": ano,
            "moeda": (df["Currency"].mode().iat[0] if df["Currency"].str.len().gt(0).any() else "USD"),
            "padrao": {"geo": PADRAO_PAIS, "com": PADRAO_CULTURA, "reg": PADRAO_REGIAO}}


# -----------------------------------------------------------------------------
# 2) HTML da aba
# -----------------------------------------------------------------------------
CSS = """
<style>
#custos-margens .cm-filtros{display:flex;flex-wrap:wrap;gap:14px;margin-bottom:20px;align-items:flex-end}
#custos-margens .cm-filtros label{display:flex;flex-direction:column;font-size:11px;font-weight:700;color:#555;text-transform:uppercase;gap:5px}
#custos-margens select{padding:8px 10px;border:1px solid #ccc;border-radius:4px;font-size:13px;min-width:190px}
#custos-margens .cm-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px;margin-bottom:22px}
#custos-margens .cm-kpi{border:1px solid #e0e0e0;border-top:4px solid #CC0000;border-radius:6px;padding:14px}
#custos-margens .cm-kpi span{display:block;font-size:10.5px;color:#777;text-transform:uppercase;font-weight:700;letter-spacing:.4px}
#custos-margens .cm-kpi strong{display:block;font-size:24px;color:#111;margin:6px 0 2px}
#custos-margens .cm-kpi small{font-size:12px;font-weight:700}
#custos-margens .cm-up{color:#2e7d32}#custos-margens .cm-down{color:#c62828}#custos-margens .cm-flat{color:#7f6000}
#custos-margens .cm-grid{display:grid;grid-template-columns:3fr 2fr;gap:22px;margin-bottom:26px}
@media(max-width:1000px){#custos-margens .cm-grid{grid-template-columns:1fr}}
#custos-margens .cm-box{border:1px solid #e0e0e0;border-radius:6px;padding:16px;overflow-x:auto}
#custos-margens .cm-box h3{margin:0 0 12px;font-size:13px;text-transform:uppercase;color:#333}
#custos-margens table{width:100%;border-collapse:collapse;font-size:12.5px}
#custos-margens th{background:#111;color:#fff;padding:7px 8px;text-align:right;font-size:11px;text-transform:uppercase}
#custos-margens th:first-child,#custos-margens td:first-child{text-align:left}
#custos-margens td{padding:6px 8px;border-bottom:1px solid #eee;text-align:right}
#custos-margens tr.cm-atual td{background:#fff4f4;font-weight:700}
#custos-margens tr.cm-sel td{background:#fff4f4;font-weight:700}
#custos-margens .cm-proj{color:#888;font-style:italic}
#custos-margens .cm-legenda{display:flex;gap:16px;font-size:11px;color:#555;margin-top:6px;flex-wrap:wrap}
#custos-margens .cm-legenda i{display:inline-block;width:12px;height:12px;border-radius:2px;margin-right:5px;vertical-align:middle}
#custos-margens .cm-fonte{font-size:11px;color:#888;font-style:italic;margin-top:10px;line-height:1.5}
#custos-margens .cm-bar{display:inline-block;height:10px;border-radius:5px;vertical-align:middle;margin-right:6px}
</style>
"""

JS = r"""
<script>
(function(){
const D = window.CM_DADOS; if(!D) return;
const $ = id => document.getElementById(id);
const fmt = (v,d=0) => v==null||isNaN(v) ? "—" : v.toLocaleString("pt-BR",{minimumFractionDigits:d,maximumFractionDigits:d});
const chaves = Object.keys(D.series).map(k => k.split("|").map(Number));
const uniq = arr => [...new Set(arr)];
function opcoes(sel, lista, atual){ sel.innerHTML = lista.map(([i,n]) => `<option value="${i}">${n}</option>`).join("");
  if(atual!=null && lista.some(([i])=>i==atual)) sel.value = atual; }
function atualizaRegioes(){
  const g = +$("cm-geo").value, c = +$("cm-com").value;
  const regs = uniq(chaves.filter(k=>k[0]==g && k[2]==c).map(k=>k[1])).sort((a,b)=>D.regs[a].localeCompare(D.regs[b]));
  const pref = D.padrao.reg[D.geos[g]];
  const reg0 = regs.find(r=>D.regs[r]===pref) ?? regs.find(r=>D.regs[r]==="Total") ?? regs[0];
  opcoes($("cm-reg"), regs.map(r=>[r,D.regs[r]]), reg0);
  desenha();
}
function atualizaCulturas(){
  const g = +$("cm-geo").value;
  const coms = uniq(chaves.filter(k=>k[0]==g).map(k=>k[2])).sort((a,b)=>D.coms[a].localeCompare(D.coms[b]));
  const atual = $("cm-com").value===""||$("cm-com").value==null ? -1 : +$("cm-com").value;
  const pad = D.coms.indexOf(D.padrao.com);
  opcoes($("cm-com"), coms.map(c=>[c,D.coms[c]]), coms.includes(atual)?atual:(coms.includes(pad)?pad:coms[0]));
  atualizaRegioes();
}
function serieAtual(){ return D.series[`${$("cm-geo").value}|${$("cm-reg").value}|${$("cm-com").value}`]; }
function kpi(rot, val, delta, unid, dec, pp, custo){
  let cls="cm-flat", seta="▬"; if(delta!=null && !isNaN(delta)){ if(delta>0.05){cls="cm-up";seta="▲"} else if(delta<-0.05){cls="cm-down";seta="▼"} }
  if(custo && cls!=="cm-flat") cls = cls==="cm-up"?"cm-down":"cm-up";
  const dtxt = delta==null||isNaN(delta) ? "sem ano anterior" : `${seta} ${delta>0?"+":""}${fmt(delta,1)}${pp?" p.p.":"%"} vs ${D.ano-1}`;
  return `<div class="cm-kpi"><span>${rot} ${D.ano}</span><strong>${fmt(val,dec)}${unid}</strong><small class="${cls}">${dtxt}</small></div>`;
}
function grafico(s){
  const anos = Object.keys(s.d).map(Number).sort((a,b)=>a-b); if(!anos.length) return "<p>Sem dados.</p>";
  const W=640,H=280,P={l:58,r:46,t:14,b:30}, iw=W-P.l-P.r, ih=H-P.t-P.b;
  const vals = anos.flatMap(a=>[s.d[a].GR,s.d[a].OC]).filter(v=>v!=null);
  const vmax = Math.max(...vals,1)*1.1;
  const mg = anos.map(a=>s.d[a].MG).filter(v=>v!=null);
  const mmin = Math.min(0,...mg)-5, mmax = Math.max(10,...mg)+5;
  const bw = iw/anos.length, y=v=>P.t+ih-(v/vmax)*ih, ym=v=>P.t+ih-((v-mmin)/(mmax-mmin))*ih;
  let o = `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Receita, custos operacionais e margem bruta por ano">`;
  for(let i=0;i<=4;i++){ const v=vmax*i/4, yy=y(v); o+=`<line x1="${P.l}" x2="${W-P.r}" y1="${yy}" y2="${yy}" stroke="#eee"/><text x="${P.l-6}" y="${yy+4}" font-size="10" text-anchor="end" fill="#777">${fmt(v)}</text>`;
    const m=mmin+(mmax-mmin)*i/4; o+=`<text x="${W-P.r+6}" y="${P.t+ih-ih*i/4+4}" font-size="10" fill="#CC0000">${fmt(m)}%</text>`; }
  anos.forEach((a,i)=>{ const x=P.l+i*bw, d=s.d[a], w=bw*0.34, proj=a>D.ano;
    if(d.GR!=null) o+=`<rect x="${x+bw*0.14}" y="${y(d.GR)}" width="${w}" height="${P.t+ih-y(d.GR)}" fill="#4a4a4a" opacity="${proj?.45:1}"><title>${a} Receita: ${fmt(d.GR)}</title></rect>`;
    if(d.OC!=null) o+=`<rect x="${x+bw*0.14+w}" y="${y(d.OC)}" width="${w}" height="${P.t+ih-y(d.OC)}" fill="#f0a500" opacity="${proj?.45:1}"><title>${a} Custos operacionais: ${fmt(d.OC)}</title></rect>`;
    o+=`<text x="${x+bw/2}" y="${H-10}" font-size="10" text-anchor="middle" fill="${a===D.ano?"#CC0000":"#555"}" font-weight="${a===D.ano?700:400}">${a}</text>`; });
  const pts = anos.map((a,i)=>s.d[a].MG!=null?`${P.l+i*bw+bw/2},${ym(s.d[a].MG)}`:null).filter(Boolean);
  o+=`<polyline points="${pts.join(" ")}" fill="none" stroke="#CC0000" stroke-width="2.5"/>`;
  anos.forEach((a,i)=>{ if(s.d[a].MG!=null) o+=`<circle cx="${P.l+i*bw+bw/2}" cy="${ym(s.d[a].MG)}" r="3.5" fill="#CC0000"><title>${a} Margem bruta: ${fmt(s.d[a].MG,1)}%</title></circle>`; });
  return o+"</svg>";
}
function ranking(){
  const g = +$("cm-geo").value, c = +$("cm-com").value, rsel = +$("cm-reg").value, linhas=[];
  for(const [k,s] of Object.entries(D.series)){ const [gg,r,cc]=k.split("|").map(Number);
    if(gg!==g || cc!==c) continue; const d=s.d[D.ano]; if(!d||d.MG==null) continue;
    const ant=s.d[D.ano-1]; linhas.push({r, n:D.regs[r], m:d.MG, gm:d.GM, dl: ant&&ant.MG!=null? d.MG-ant.MG : null}); }
  linhas.sort((a,b)=>b.m-a.m);
  if(!linhas.length) return "<p>Sem dados de margem para o ano atual.</p>";
  const max = Math.max(...linhas.map(l=>Math.abs(l.m)),1);
  return `<table><thead><tr><th>#</th><th>Estado/Região</th><th>Margem bruta ${D.ano}</th><th>Margem bruta (valor)</th><th>Δ vs ${D.ano-1}</th></tr></thead><tbody>`+
    linhas.map((l,i)=>`<tr class="${l.r===rsel?"cm-sel":""}"><td>${i+1}</td><td>${l.n}</td><td><span class="cm-bar" style="width:${Math.round(Math.abs(l.m)/max*70)}px;background:${l.m>=0?"#70ad47":"#c00000"}"></span>${fmt(l.m,1)}%</td><td>${fmt(l.gm)}</td><td class="${l.dl==null?"":l.dl>=0?"cm-up":"cm-down"}">${l.dl==null?"—":(l.dl>0?"+":"")+fmt(l.dl,1)+" p.p."}</td></tr>`).join("")+"</tbody></table>";
}
function desenha(){
  const s = serieAtual();
  if(!s){ $("cm-kpis").innerHTML="<p>Sem dados para esta combinação.</p>"; $("cm-grafico").innerHTML=""; $("cm-tabela").innerHTML=""; $("cm-ranking").innerHTML=""; return; }
  const a=s.d[D.ano]||{}, b=s.d[D.ano-1]||{}, u=s.u?` <small style="font-size:11px;color:#888">${s.u}</small>`:"";
  const pct=(x,y)=>x!=null&&y?(x/Math.abs(y)-Math.sign(y))*100:null;
  $("cm-kpis").innerHTML = kpi("Receita bruta",a.GR,pct(a.GR,b.GR),u,0)
    + kpi("Custos operacionais",a.OC,pct(a.OC,b.OC),u,0,false,true)
    + kpi("Margem bruta",a.GM,pct(a.GM,b.GM),u,0)
    + kpi("Margem bruta %",a.MG,(a.MG!=null&&b.MG!=null)?a.MG-b.MG:null,"%",1,true);
  $("cm-grafico").innerHTML = grafico(s);
  const anos = Object.keys(s.d).map(Number).sort((x,y)=>x-y);
  $("cm-tabela").innerHTML = `<table><thead><tr><th>Ano-safra</th><th>Receita</th><th>Custos oper.</th><th>Margem bruta</th><th>Margem %</th></tr></thead><tbody>`+
    anos.map(y=>{const d=s.d[y]; return `<tr class="${y===D.ano?"cm-atual":""}"><td>${y}${y>D.ano?' <span class="cm-proj">(proj.)</span>':""}</td><td>${fmt(d.GR)}</td><td>${fmt(d.OC)}</td><td>${fmt(d.GM)}</td><td>${fmt(d.MG,1)}%</td></tr>`}).join("")+"</tbody></table>";
  $("cm-ranking-titulo").textContent = `Ranking de margem bruta ${D.ano} — ${D.coms[+$("cm-com").value]} · ${D.geos[+$("cm-geo").value]} (por estado/região)`;
  $("cm-ranking").innerHTML = ranking();
}
opcoes($("cm-geo"), D.geos.map((n,i)=>[i,n]), Math.max(0,D.geos.indexOf(D.padrao.geo)));
$("cm-geo").addEventListener("change", atualizaCulturas);
$("cm-com").addEventListener("change", atualizaRegioes);
$("cm-reg").addEventListener("change", desenha);
atualizaCulturas();
})();
</script>
"""


def bloco_html(dados, origem, data_base):
    if not dados or not dados["series"]:
        corpo = ('<div class="stale-data-banner">Dados de Custos & Margens indisponíveis nesta execução '
                 '(S&P não respondeu ou a base veio sem as categorias esperadas).</div>')
        script = ""
    else:
        corpo = f'''
<div class="cm-filtros">
  <label><span data-pt="País" data-en="Country">País</span><select id="cm-geo"></select></label>
  <label><span data-pt="Cultura" data-en="Crop">Cultura</span><select id="cm-com"></select></label>
  <label><span data-pt="Estado/Região" data-en="State/Region">Estado/Região</span><select id="cm-reg"></select></label>
</div>
<div class="cm-kpis" id="cm-kpis" aria-live="polite"></div>
<div class="cm-grid">
  <div class="cm-box"><h3 data-pt="Receita × Custos operacionais por hectare e margem bruta (%)" data-en="Revenue × Operating costs per hectare and gross margin (%)">Receita × Custos operacionais por hectare e margem bruta (%)</h3><div id="cm-grafico"></div>
    <div class="cm-legenda"><span><i style="background:#4a4a4a"></i>Receita bruta</span><span><i style="background:#f0a500"></i>Custos operacionais</span><span><i style="background:#CC0000;height:3px"></i>Margem bruta % (eixo direito)</span><span>Barras claras = projeção</span></div></div>
  <div class="cm-box"><h3 data-pt="Série anual" data-en="Annual series">Série anual</h3><div id="cm-tabela"></div></div>
</div>
<div class="cm-box"><h3 id="cm-ranking-titulo">Ranking de margem bruta</h3><div id="cm-ranking"></div></div>
<p class="cm-fonte" data-pt="Fonte: {origem} — Agriculture Costs & Margins › Production economics (Crops), {dados["moeda"]} por hectare, por estado/região. Custos operacionais = variable expenses da S&P (insumos como fertilizantes, agroquímicos e sementes). Margem bruta = receita bruta − custos operacionais; NÃO inclui custos fixos (terra, impostos, depreciação) nem juros. Estimativas modeladas pela S&P (não são levantamento de fazendas); dados por ano-safra; anos após {dados["ano"]} são projeções. Base de {data_base:%d/%m/%Y}. Uso interno AGCO." data-en="Source: {origem} — Agriculture Costs & Margins › Production economics (Crops), {dados["moeda"]} per hectare, by state/region. Operating costs = S&P variable expenses (inputs such as fertilizers, agrochemicals and seeds). Gross margin = gross revenue − operating costs; does NOT include fixed costs (land, taxes, depreciation) or financing. Modeled estimates by S&P (not farm surveys); crop-year basis; years after {dados["ano"]} are projections. Data as of {data_base:%d/%m/%Y}. AGCO internal use.">Fonte: {origem} — Agriculture Costs &amp; Margins › Production economics (Crops), {dados["moeda"]} por hectare, por estado/região.
Custos operacionais = variable expenses da S&amp;P (insumos como fertilizantes, agroquímicos e sementes).
Margem bruta = receita bruta − custos operacionais; <strong>não</strong> inclui custos fixos (terra, impostos, depreciação) nem juros.
Estimativas modeladas pela S&amp;P (não são levantamento de fazendas); dados por ano-safra; anos após {dados["ano"]} são projeções.
Base de {data_base:%d/%m/%Y}. Uso interno AGCO.</p>'''
        script = ("<script>window.CM_DADOS=" + json.dumps(dados, ensure_ascii=False, separators=(",", ":"))
                  + ";</script>" + JS)
    secao = (f'<div id="custos-margens" class="tab-content">\n'
             f'<h2 class="country-title" data-pt="🌐 Custos & Margens do Produtor" '
             f'data-en="🌐 Farm Costs & Margins">🌐 Custos & Margens do Produtor</h2>\n{corpo}\n</div>')
    return secao, CSS + script


def injetar(html, secao, extras):
    """Coloca o botão (no fim das abas), a seção e o CSS/JS no index.html. Pode rodar várias vezes."""
    html = re.sub(re.escape(INICIO_MARCA) + r".*?" + re.escape(FIM_MARCA), "", html, flags=re.S)
    botao = (f'{INICIO_MARCA}<button class="tab-btn" onclick="switchTab(event, \'custos-margens\')" '
             f'data-pt="🌐 Custos & Margens" data-en="🌐 Costs & Margins">🌐 Custos & Margens</button>{FIM_MARCA}')
    botoes = list(re.finditer(r'<button class="tab-btn[^"]*"[^>]*>.*?</button>', html, flags=re.S))
    if not botoes:
        raise RuntimeError("Não encontrei as abas (tab-btn) no index.html.")
    fim = botoes[-1].end()
    html = html[:fim] + "\n" + botao + html[fim:]
    secao = f"{INICIO_MARCA}{secao}{FIM_MARCA}\n"
    pos = html.find('<div class="footer"')
    if pos == -1:
        raise RuntimeError("Não encontrei o rodapé (div.footer) no index.html.")
    corte = html.rfind("</div>", 0, pos)   # fecha o content-wrapper
    html = html[:corte] + secao + html[corte:]
    html = html.replace("</body>", f"{INICIO_MARCA}{extras}{FIM_MARCA}\n</body>", 1)
    return html


def main():
    print("💹 Custos & Margens (S&P Global) — v3 (margem bruta, estados abertos, ano de referência automático)...")
    if not INDEX_HTML.exists():
        print("   ❌ index.html não existe. Rode antes o gerador_dashboard_early_signals.py.")
        return 1
    df, origem, data_base = obter_dados()
    dados = preparar(df) if df is not None else None
    if dados:
        print(f"   {len(dados['geos'])} países | {len(dados['regs'])} estados/regiões | "
              f"{len(dados['coms'])} culturas | {len(dados['series'])} séries")
    else:
        print("   ⚠ Nenhuma série válida — a aba mostrará aviso de dados indisponíveis.")
    secao, extras = bloco_html(dados, origem, data_base)
    html = injetar(INDEX_HTML.read_text(encoding="utf-8"), secao, extras)
    INDEX_HTML.write_text(html, encoding="utf-8")
    print(f"   ✅ Aba 'Custos & Margens' inserida no index.html ({INDEX_HTML.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
