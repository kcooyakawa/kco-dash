"""
KCO Dash — coletor de dados
Roda no GitHub Actions (ou no seu Mac) e gera dados/dados.json para o painel.
Não usa IA nem tokens do Claude: só as APIs oficiais da Shopify, Meta e Google.

Variáveis de ambiente (GitHub Secrets):
  SHOPIFY_LOJA          ex: pumpthejam.myshopify.com
  SHOPIFY_TOKEN         token do app personalizado (Admin API), ou
  SHOPIFY_CLIENT_ID / SHOPIFY_CLIENT_SECRET  app do Dev Dashboard
  META_TOKEN            token de usuário do sistema (Meta Business)
  META_CONTA_ANUNCIOS   ex: act_1234567890
  GA4_PROPRIEDADE       (opcional) ex: 123456789
  GA4_CREDENCIAIS_JSON  (opcional) conteúdo do JSON da conta de serviço
  DIAS                  (opcional) janela de análise, padrão 90
"""
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import requests

DIAS = int(os.getenv("DIAS", "90"))
AGORA = datetime.now(timezone.utc)
INICIO = AGORA - timedelta(days=DIAS)
LANCAMENTO = os.getenv("LANCAMENTO", "2026-12-06")  # abertura oficial da loja
TAG_TESTE = "teste"  # pedidos/clientes com essa tag na Shopify ficam fora dos números
SAIDA = os.path.join(os.path.dirname(__file__), "..", "dados", "dados.json")
TECIDOS = ("Quality", "Prime", "Pima")
TAMANHOS = ("P", "M", "G", "GG", "XGG")


def log(msg):
    print(f"[kco-dash] {msg}", file=sys.stderr)


# ---------------------------------------------------------------- Shopify
_TOKEN_SHOPIFY = None
def shopify_token():
    """Token fixo (SHOPIFY_TOKEN) ou, no modelo novo do Dev Dashboard,
    token gerado na hora com SHOPIFY_CLIENT_ID + SHOPIFY_CLIENT_SECRET."""
    global _TOKEN_SHOPIFY
    if _TOKEN_SHOPIFY:
        return _TOKEN_SHOPIFY
    loja = os.getenv("SHOPIFY_LOJA")
    if os.getenv("SHOPIFY_TOKEN"):
        _TOKEN_SHOPIFY = os.getenv("SHOPIFY_TOKEN")
    elif loja and os.getenv("SHOPIFY_CLIENT_ID") and os.getenv("SHOPIFY_CLIENT_SECRET"):
        r = requests.post(f"https://{loja}/admin/oauth/access_token", data={
            "grant_type": "client_credentials",
            "client_id": os.getenv("SHOPIFY_CLIENT_ID"),
            "client_secret": os.getenv("SHOPIFY_CLIENT_SECRET")}, timeout=60)
        if not r.ok:
            import re as _re
            t = _re.search(r"<title>(.*?)</title>", r.text, _re.S)
            cid, sec = os.getenv("SHOPIFY_CLIENT_ID"), os.getenv("SHOPIFY_CLIENT_SECRET")
            log(f"Shopify recusou o token ({r.status_code}): {(t.group(1).strip() if t else r.text[:300])} | "
                f"loja termina em myshopify.com={loja.strip().endswith('.myshopify.com')} "
                f"espacos loja/id/secret={loja!=loja.strip()}/{cid!=cid.strip()}/{sec!=sec.strip()} "
                f"tamanho id/secret={len(cid.strip())}/{len(sec.strip())} secret_prefixo={sec.strip()[:6]=='shpss_'}")
        r.raise_for_status()
        _TOKEN_SHOPIFY = r.json()["access_token"]
    return _TOKEN_SHOPIFY
def shopify_pedidos():
    loja, token = os.getenv("SHOPIFY_LOJA"), shopify_token()
    if not (loja and token):
        log("Shopify sem credenciais — pulando")
        return None
    url = f"https://{loja}/admin/api/2025-10/graphql.json"
    q = """
    query($cursor:String,$q:String){
      orders(first:100, after:$cursor, query:$q, sortKey:CREATED_AT){
        pageInfo{hasNextPage endCursor}
        nodes{
          id createdAt displayFinancialStatus tags
          totalPriceSet{shopMoney{amount}}
          discountCodes
          customer{id email firstName lastName createdAt numberOfOrders tags}
          customerJourneySummary{firstVisit{source utmParameters{source medium campaign}}}
          lineItems(first:50){nodes{title quantity variantTitle
            originalTotalSet{shopMoney{amount}}}}
        }
      }
    }"""
    pedidos, cursor = [], None
    filtro = f"created_at:>={INICIO.date().isoformat()} -financial_status:refunded"
    while True:
        r = requests.post(url, json={"query": q, "variables": {"cursor": cursor, "q": filtro}},
                          headers={"X-Shopify-Access-Token": token}, timeout=60)
        r.raise_for_status()
        d = r.json()
        if "errors" in d:
            raise RuntimeError(d["errors"])
        bloco = d["data"]["orders"]
        pedidos += bloco["nodes"]
        if not bloco["pageInfo"]["hasNextPage"]:
            break
        cursor = bloco["pageInfo"]["endCursor"]
    total = len(pedidos)
    pedidos = [p for p in pedidos if not eh_teste(p)]
    log(f"Shopify: {len(pedidos)} pedidos ({total - len(pedidos)} de teste ignorados)")
    return pedidos


def eh_teste(p):
    tags = [t.lower() for t in (p.get("tags") or []) + ((p.get("customer") or {}).get("tags") or [])]
    return TAG_TESTE in tags


def detectar(texto, opcoes):
    texto = (texto or "").replace("/", " ").split()
    for o in opcoes:
        if o in texto or o.lower() in [t.lower() for t in texto]:
            return o
    return "Outro"


def processar_loja(pedidos):
    por_dia = defaultdict(lambda: {"receita": 0.0, "pedidos": 0})
    produtos, tecidos, tamanhos, cupons, origens = Counter(), Counter(), Counter(), Counter(), Counter()
    receita_cupom = Counter()
    clientes = {}
    for p in pedidos:
        dia = p["createdAt"][:10]
        valor = float(p["totalPriceSet"]["shopMoney"]["amount"])
        por_dia[dia]["receita"] += valor
        por_dia[dia]["pedidos"] += 1
        for c in p.get("discountCodes") or []:
            cupons[c] += 1
            receita_cupom[c] += valor
        j = (p.get("customerJourneySummary") or {}).get("firstVisit") or {}
        utm = j.get("utmParameters") or {}
        origens[(utm.get("source") or j.get("source") or "direto").lower()] += valor
        for li in p["lineItems"]["nodes"]:
            produtos[li["title"]] += li["quantity"]
            tecidos[detectar(li.get("variantTitle"), TECIDOS)] += li["quantity"]
            tamanhos[detectar(li.get("variantTitle"), TAMANHOS)] += li["quantity"]
        cli = p.get("customer")
        if cli:
            c = clientes.setdefault(cli["id"], {
                "nome": f'{cli.get("firstName") or ""} {cli.get("lastName") or ""}'.strip() or "Cliente",
                "email": cli.get("email") or "", "pedidos": 0, "gasto": 0.0,
                "primeira": dia, "ultima": dia, "total_historico": int(cli.get("numberOfOrders") or 0)})
            c["pedidos"] += 1
            c["gasto"] += valor
            c["primeira"] = min(c["primeira"], dia)
            c["ultima"] = max(c["ultima"], dia)

    hoje = AGORA.date()
    for c in clientes.values():
        dias_sem = (hoje - datetime.fromisoformat(c["ultima"]).date()).days
        c["dias_sem_comprar"] = dias_sem
        if c["total_historico"] >= 3:
            c["segmento"] = "Fã"
        elif c["total_historico"] == 2:
            c["segmento"] = "Recorrente"
        elif dias_sem > 60:
            c["segmento"] = "Sumido"
        else:
            c["segmento"] = "Novo"

    receita = sum(v["receita"] for v in por_dia.values())
    n = sum(v["pedidos"] for v in por_dia.values())
    serie = [{"dia": d, **por_dia[d]} for d in sorted(por_dia)]
    return {
        "kpis": {"receita": round(receita, 2), "pedidos": n,
                 "ticket_medio": round(receita / n, 2) if n else 0,
                 "clientes": len(clientes),
                 "recorrentes": sum(1 for c in clientes.values() if c["total_historico"] >= 2)},
        "serie_diaria": serie,
        "top_produtos": [{"nome": k, "qtd": v} for k, v in produtos.most_common(10)],
        "tecidos": dict(tecidos), "tamanhos": {t: tamanhos.get(t, 0) for t in TAMANHOS},
        "cupons": [{"codigo": k, "usos": v, "receita": round(receita_cupom[k], 2)} for k, v in cupons.most_common(10)],
        "receita_por_origem": dict(origens),
        "clientes": sorted(clientes.values(), key=lambda c: -c["gasto"])[:300],
    }


# ---------------------------------------------------------------- Meta Ads
def meta_campanhas():
    token, conta = os.getenv("META_TOKEN"), os.getenv("META_CONTA_ANUNCIOS")
    if not (token and conta):
        log("Meta sem credenciais — pulando")
        return None
    url = f"https://graph.facebook.com/v21.0/{conta}/insights"
    params = {
        "access_token": token, "level": "campaign", "time_increment": 1, "limit": 500,
        "fields": "campaign_name,date_start,spend,impressions,clicks,ctr,cpc,actions,action_values",
        "time_range": json.dumps({"since": INICIO.date().isoformat(), "until": AGORA.date().isoformat()}),
    }
    linhas = []
    while url:
        r = requests.get(url, params=params, timeout=60)
        r.raise_for_status()
        d = r.json()
        linhas += d.get("data", [])
        url, params = d.get("paging", {}).get("next"), None

    def acao(lista, tipo):
        for a in lista or []:
            if a["action_type"] in (tipo, f"offsite_conversion.fb_pixel_{tipo}"):
                return float(a["value"])
        return 0.0

    camp = defaultdict(lambda: {"gasto": 0, "impressoes": 0, "cliques": 0, "compras": 0, "receita": 0, "carrinho": 0})
    dia = defaultdict(lambda: {"gasto": 0, "cliques": 0, "compras": 0})
    for l in linhas:
        c = camp[l["campaign_name"]]
        g = float(l.get("spend", 0))
        c["gasto"] += g
        c["impressoes"] += int(l.get("impressions", 0))
        c["cliques"] += int(l.get("clicks", 0))
        c["compras"] += acao(l.get("actions"), "purchase")
        c["carrinho"] += acao(l.get("actions"), "add_to_cart")
        c["receita"] += acao(l.get("action_values"), "purchase")
        dd = dia[l["date_start"]]
        dd["gasto"] += g
        dd["cliques"] += int(l.get("clicks", 0))
        dd["compras"] += acao(l.get("actions"), "purchase")
    out = []
    for nome, c in camp.items():
        out.append({"nome": nome, **{k: round(v, 2) for k, v in c.items()},
                    "ctr": round(100 * c["cliques"] / c["impressoes"], 2) if c["impressoes"] else 0,
                    "cpc": round(c["gasto"] / c["cliques"], 2) if c["cliques"] else 0,
                    "roas": round(c["receita"] / c["gasto"], 2) if c["gasto"] else 0})
    log(f"Meta: {len(out)} campanhas")
    return {"campanhas": sorted(out, key=lambda c: -c["gasto"]),
            "serie_diaria": [{"dia": d, **dia[d]} for d in sorted(dia)]}


# ---------------------------------------------------------------- GA4
def ga4_trafego():
    prop, cred = os.getenv("GA4_PROPRIEDADE"), os.getenv("GA4_CREDENCIAIS_JSON")
    if not (prop and cred):
        log("GA4 sem credenciais — pulando")
        return None
    from google.analytics.data_v1beta import BetaAnalyticsDataClient
    from google.analytics.data_v1beta.types import DateRange, Dimension, Metric, RunReportRequest
    from google.oauth2 import service_account
    cliente = BetaAnalyticsDataClient(credentials=service_account.Credentials.from_service_account_info(json.loads(cred)))
    def rel(dims, mets, limite=100, inicio=None):
        r = cliente.run_report(RunReportRequest(
            property=f"properties/{prop}", limit=limite,
            dimensions=[Dimension(name=d) for d in dims], metrics=[Metric(name=m) for m in mets],
            date_ranges=[DateRange(start_date=inicio or f"{DIAS}daysAgo", end_date="today")]))
        return [([x.value for x in row.dimension_values], [float(x.value) for x in row.metric_values]) for row in r.rows]

    fontes = [{"fonte": d[0], "sessoes": int(m[0]), "carrinho": int(m[1]), "compras": int(m[2])}
              for d, m in rel(["sessionSource"], ["sessions", "addToCarts", "ecommercePurchases"])]
    # visão geral do site: pessoas, sessões e tempo de engajamento
    tot = rel([], ["activeUsers", "sessions", "userEngagementDuration", "screenPageViews", "engagedSessions"])
    u, ses, eng, pv, engs = tot[0][1] if tot else (0, 0, 0, 0, 0)
    serie = sorted([{"dia": f"{d[0][:4]}-{d[0][4:6]}-{d[0][6:]}", "pessoas": int(m[0]), "sessoes": int(m[1]),
                     "tempo_medio_s": round(m[2] / m[1], 1) if m[1] else 0}
                    for d, m in rel(["date"], ["activeUsers", "sessions", "userEngagementDuration"], 400)], key=lambda x: x["dia"])
    paginas = [{"pagina": d[0], "visualizacoes": int(m[0]), "pessoas": int(m[1]),
                "tempo_medio_s": round(m[2] / m[1], 1) if m[1] else 0}
               for d, m in rel(["pagePath"], ["screenPageViews", "activeUsers", "userEngagementDuration"], 50)]
    log(f"GA4: {int(u)} pessoas, {len(paginas)} páginas")
    # desde o lançamento (o GA4 já tira o IP de casa pelo filtro de tráfego interno)
    lanc = None
    try:
        lt = rel([], ["activeUsers", "newUsers", "sessions", "addToCarts", "ecommercePurchases"], inicio=LANCAMENTO)
        lu, ln, ls, lc, lp = lt[0][1] if lt else (0, 0, 0, 0, 0)
        cidades = [{"cidade": d[0] or "—", "pessoas": int(m[0])}
                   for d, m in rel(["city"], ["activeUsers"], 10, inicio=LANCAMENTO)]
        fontes_l = [{"fonte": d[0], "pessoas": int(m[0])}
                    for d, m in rel(["sessionSource"], ["activeUsers"], 10, inicio=LANCAMENTO)]
        pags_l = [{"pagina": d[0], "pessoas": int(m[1]), "visualizacoes": int(m[0]),
                   "tempo_medio_s": round(m[2] / m[1], 1) if m[1] else 0}
                  for d, m in rel(["pagePath"], ["screenPageViews", "activeUsers", "userEngagementDuration"], 30, inicio=LANCAMENTO)]
        lanc = {"paginas": sorted(pags_l, key=lambda x: -x["tempo_medio_s"]), "pessoas": int(lu), "novos": int(ln), "sessoes": int(ls), "carrinho": int(lc), "compras": int(lp),
                "cidades": sorted(cidades, key=lambda c: -c["pessoas"]),
                "fontes": sorted(fontes_l, key=lambda f: -f["pessoas"])}
    except Exception as e:
        log(f"GA4 lançamento: {e}")
    return {"fontes": sorted(fontes, key=lambda f: -f["sessoes"])[:12],
            "sessoes": sum(f["sessoes"] for f in fontes),
            "carrinho": sum(f["carrinho"] for f in fontes),
            "pessoas": int(u), "visualizacoes": int(pv),
            "tempo_medio_s": round(eng / ses, 1) if ses else 0,
            "taxa_engajamento": round(100 * engs / ses, 1) if ses else 0,
            "serie_diaria": serie,
            "paginas": sorted(paginas, key=lambda p: -p["visualizacoes"]),
            "lancamento": lanc}


# ---------------------------------------------------------------- Instagram
_META_IDS = None
def meta_ids():
    """Descobre a Página e o Instagram ligados ao token (se IG_CONTA/FB_PAGINA não vierem)."""
    global _META_IDS
    if _META_IDS is None:
        _META_IDS = (os.getenv("FB_PAGINA"), os.getenv("IG_CONTA"))
        token = os.getenv("META_TOKEN")
        if token and not all(_META_IDS):
            d = requests.get("https://graph.facebook.com/v21.0/me/accounts", params={
                "access_token": token, "fields": "id,name,instagram_business_account"},
                timeout=60).json()
            for pg in d.get("data", []):
                ig = (pg.get("instagram_business_account") or {}).get("id")
                _META_IDS = (_META_IDS[0] or pg["id"], _META_IDS[1] or ig)
                log(f"Meta: página {pg.get('name')} encontrada")
                if ig:
                    break
    return _META_IDS


def instagram():
    token, conta = os.getenv("META_TOKEN"), meta_ids()[1]
    if not (token and conta):
        log("Instagram sem credenciais (IG_CONTA) — pulando")
        return None
    g = "https://graph.facebook.com/v21.0"
    perfil = requests.get(f"{g}/{conta}", params={"access_token": token,
        "fields": "username,followers_count,media_count"}, timeout=60).json()
    if "error" in perfil:
        raise RuntimeError(perfil["error"].get("message"))
    posts, url = [], f"{g}/{conta}/media"
    params = {"access_token": token, "limit": 50,
              "fields": "id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count,thumbnail_url,media_url"}
    while url and len(posts) < 100:
        d = requests.get(url, params=params, timeout=60).json()
        posts += d.get("data", [])
        url, params = d.get("paging", {}).get("next"), None
    out = []
    for m in posts:
        ins = {}
        for metricas in ("views,reach,saved,shares,total_interactions", "reach,saved,shares,total_interactions", "reach"):
            r = requests.get(f"{g}/{m['id']}/insights", params={"access_token": token, "metric": metricas}, timeout=60).json()
            if "data" in r:
                ins = {x["name"]: (x.get("values") or [{}])[0].get("value", x.get("total_value", {}).get("value", 0)) for x in r["data"]}
                break
        out.append({"id": m["id"], "data": m["timestamp"][:10], "tipo": m.get("media_product_type") or m.get("media_type"),
                    "legenda": (m.get("caption") or "")[:90], "link": m.get("permalink"),
                    "imagem": m.get("thumbnail_url") or m.get("media_url"),
                    "curtidas": m.get("like_count", 0), "comentarios": m.get("comments_count", 0),
                    "visualizacoes": ins.get("views", 0), "alcance": ins.get("reach", 0),
                    "salvos": ins.get("saved", 0), "compartilhamentos": ins.get("shares", 0),
                    "interacoes": ins.get("total_interactions", m.get("like_count", 0) + m.get("comments_count", 0))})
    log(f"Instagram: {len(out)} posts")
    return {"usuario": perfil.get("username"), "seguidores": perfil.get("followers_count", 0),
            "total_posts": perfil.get("media_count", 0), "posts": out}


# ---------------------------------------------------------------- Shopify: sessões da loja
def shopify_sessoes():
    loja, token = os.getenv("SHOPIFY_LOJA"), shopify_token()
    if not (loja and token):
        return None
    url = f"https://{loja}/admin/api/2025-10/graphql.json"
    q = "query($q:String!){shopifyqlQuery(query:$q){tableData{columns{name} rows} parseErrors}}"
    def rodar(ql):
        d = requests.post(url, json={"query": q, "variables": {"q": ql}},
                          headers={"X-Shopify-Access-Token": token}, timeout=60).json()
        if "errors" in d:
            raise RuntimeError(d["errors"])
        r = d["data"]["shopifyqlQuery"]
        if r.get("parseErrors"):
            raise RuntimeError(r["parseErrors"])
        t = r["tableData"]
        cols = [c["name"] for c in t["columns"]]
        return [dict(zip(cols, row)) if isinstance(row, list) else row for row in t["rows"]]
    dia = rodar(f"FROM sessions SHOW sessions TIMESERIES day SINCE -{DIAS}d UNTIL today")
    try:
        origem = rodar(f"FROM sessions SHOW sessions GROUP BY referrer_source SINCE -{DIAS}d UNTIL today ORDER BY sessions DESC LIMIT 10")
    except Exception as e:
        log(f"Shopify sessões por origem: {e}")
        origem = []
    try:
        paginas = rodar(f"FROM sessions SHOW sessions GROUP BY landing_page_path SINCE -{DIAS}d UNTIL today ORDER BY sessions DESC LIMIT 25")
    except Exception as e:
        log(f"Shopify sessões por página: {e}")
        paginas = []
    num = lambda v: int(float(v or 0))
    por_dia = [{"data": str(r.get("day", ""))[:10], "sessoes": num(r.get("sessions"))} for r in dia]
    log(f"Shopify sessões: {sum(x['sessoes'] for x in por_dia)}")
    return {"por_dia": por_dia, "total": sum(x["sessoes"] for x in por_dia),
            "paginas": [{"pagina": r.get("landing_page_path") or "/", "sessoes": num(r.get("sessions"))} for r in paginas],
            "origens": [{"origem": r.get("referrer_source") or "direto", "sessoes": num(r.get("sessions"))} for r in origem]}


# ---------------------------------------------------------------- Facebook (Página)
def facebook():
    token, pagina = os.getenv("META_TOKEN"), meta_ids()[0]
    if not (token and pagina):
        log("Facebook sem credenciais (FB_PAGINA) — pulando")
        return None
    g = "https://graph.facebook.com/v21.0"
    p = requests.get(f"{g}/{pagina}", params={"access_token": token,
        "fields": "name,followers_count,fan_count,access_token"}, timeout=60).json()
    if "error" in p:
        raise RuntimeError(p["error"].get("message"))
    pt = p.get("access_token", token)
    campos = "id,message,created_time,permalink_url,full_picture,shares,reactions.summary(true).limit(0),comments.summary(true).limit(0)"
    d = {}
    for rota in ("published_posts", "posts"):
        d = requests.get(f"{g}/{pagina}/{rota}", params={"access_token": pt, "limit": 50, "fields": campos}, timeout=60).json()
        if "error" not in d:
            break
    if "error" in d:
        log(f"Facebook: posts indisponíveis ({d['error'].get('message','')[:80]}) — mostrando só a Página")
        d = {}
    posts = []
    for m in d.get("data", []):
        ins = requests.get(f"{g}/{m['id']}/insights", params={"access_token": pt,
            "metric": "post_impressions,post_impressions_unique"}, timeout=60).json()
        v = {x["name"]: (x.get("values") or [{}])[0].get("value", 0) for x in ins.get("data", [])}
        posts.append({"id": m["id"], "data": m["created_time"][:10], "legenda": (m.get("message") or "")[:90],
                      "link": m.get("permalink_url"), "imagem": m.get("full_picture"),
                      "visualizacoes": v.get("post_impressions", 0), "alcance": v.get("post_impressions_unique", 0),
                      "reacoes": m.get("reactions", {}).get("summary", {}).get("total_count", 0),
                      "comentarios": m.get("comments", {}).get("summary", {}).get("total_count", 0),
                      "compartilhamentos": m.get("shares", {}).get("count", 0)})
    log(f"Facebook: {len(posts)} posts")
    return {"nome": p.get("name"), "seguidores": p.get("followers_count") or p.get("fan_count", 0), "posts": posts}


# ---------------------------------------------------------------- YouTube (Data API v3, dados públicos do canal)
def youtube():
    chave, canal = os.getenv("YT_API_KEY"), os.getenv("YT_CANAL")
    if not (chave and canal):
        log("YouTube sem credenciais (YT_API_KEY / YT_CANAL) — pulando")
        return None
    g = "https://www.googleapis.com/youtube/v3"
    canal = canal.strip()
    filtro = {"id": canal} if canal.startswith("UC") else {"forHandle": canal if canal.startswith("@") else "@" + canal}
    c = requests.get(f"{g}/channels", params={"key": chave, "part": "snippet,statistics,contentDetails", **filtro}, timeout=60).json()
    if "error" in c:
        raise RuntimeError(c["error"].get("message"))
    if not c.get("items"):
        raise RuntimeError(f"canal {canal} não encontrado")
    ch = c["items"][0]
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, token = [], None
    while len(ids) < 100:
        d = requests.get(f"{g}/playlistItems", params={"key": chave, "part": "contentDetails", "playlistId": uploads,
                         "maxResults": 50, **({"pageToken": token} if token else {})}, timeout=60).json()
        ids += [i["contentDetails"]["videoId"] for i in d.get("items", [])]
        token = d.get("nextPageToken")
        if not token:
            break
    posts = []
    for k in range(0, len(ids), 50):
        v = requests.get(f"{g}/videos", params={"key": chave, "part": "snippet,statistics", "id": ",".join(ids[k:k+50])}, timeout=60).json()
        for x in v.get("items", []):
            st, sn = x.get("statistics", {}), x["snippet"]
            posts.append({"id": x["id"], "data": sn["publishedAt"][:10], "legenda": sn.get("title", "")[:90],
                          "link": f"https://youtu.be/{x['id']}", "imagem": (sn.get("thumbnails", {}).get("medium") or {}).get("url"),
                          "visualizacoes": int(st.get("viewCount", 0)), "curtidas": int(st.get("likeCount", 0)),
                          "comentarios": int(st.get("commentCount", 0)), "compartilhamentos": 0})
    est = ch.get("statistics", {})
    log(f"YouTube: {len(posts)} vídeos")
    return {"nome": ch["snippet"]["title"], "seguidores": int(est.get("subscriberCount", 0)),
            "visualizacoes_canal": int(est.get("viewCount", 0)), "posts": posts}


# ---------------------------------------------------------------- TikTok (Display API)
TT_ARQ = os.path.join(os.path.dirname(__file__), "..", "tiktok", "token.json")
def descriptografar(env: dict, senha: str) -> bytes:
    import base64
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    d = lambda s: base64.b64decode(s)
    chave = PBKDF2HMAC(hashes.SHA256(), 32, d(env["sal"]), 200_000).derive(senha.encode())
    return AESGCM(chave).decrypt(d(env["iv"]), d(env["dados"]), None)

def tt_token_ler():
    if os.getenv("TIKTOK_REFRESH_TOKEN"):
        return os.getenv("TIKTOK_REFRESH_TOKEN")
    if os.path.exists(TT_ARQ) and os.getenv("DASH_SENHA"):
        return descriptografar(json.load(open(TT_ARQ)), os.getenv("DASH_SENHA")).decode()
    return None

def tt_token_salvar(rt):
    if rt and os.getenv("DASH_SENHA"):
        json.dump(criptografar(rt.encode(), os.getenv("DASH_SENHA")), open(TT_ARQ, "w"))


def tiktok():
    ck, cs, rt = os.getenv("TIKTOK_CLIENT_KEY"), os.getenv("TIKTOK_CLIENT_SECRET"), tt_token_ler()
    if not (ck and cs and rt):
        log("TikTok sem credenciais — pulando")
        return None
    t = requests.post("https://open.tiktokapis.com/v2/oauth/token/", data={"client_key": ck, "client_secret": cs,
        "grant_type": "refresh_token", "refresh_token": rt}, timeout=60).json()
    if "access_token" not in t:
        raise RuntimeError(t)
    tt_token_salvar(t.get("refresh_token"))
    h = {"Authorization": f"Bearer {t['access_token']}"}
    u = requests.get("https://open.tiktokapis.com/v2/user/info/", headers=h, params={
        "fields": "display_name,follower_count,likes_count,video_count"}, timeout=60).json()
    u = u.get("data", {}).get("user", {})
    vids, cursor = [], None
    while len(vids) < 100:
        body = {"max_count": 20, **({"cursor": cursor} if cursor else {})}
        d = requests.post("https://open.tiktokapis.com/v2/video/list/", headers=h, json=body, params={
            "fields": "id,title,create_time,cover_image_url,share_url,view_count,like_count,comment_count,share_count"},
            timeout=60).json().get("data", {})
        vids += d.get("videos", [])
        if not d.get("has_more"):
            break
        cursor = d.get("cursor")
    posts = [{"id": v["id"], "data": datetime.fromtimestamp(v["create_time"], timezone.utc).date().isoformat(),
              "legenda": (v.get("title") or "")[:90], "link": v.get("share_url"), "imagem": v.get("cover_image_url"),
              "visualizacoes": v.get("view_count", 0), "curtidas": v.get("like_count", 0),
              "comentarios": v.get("comment_count", 0), "compartilhamentos": v.get("share_count", 0)} for v in vids]
    log(f"TikTok: {len(posts)} vídeos")
    return {"nome": u.get("display_name"), "seguidores": u.get("follower_count", 0),
            "curtidas": u.get("likes_count", 0), "posts": posts}


def seguro(nome, fn):
    try:
        return fn()
    except Exception as e:  # um serviço com erro não derruba o painel
        log(f"ERRO em {nome}: {e}")
        return None


def loja_lancamento(pedidos):
    ps = [p for p in pedidos if p["createdAt"][:10] >= LANCAMENTO]
    rec = sum(float(p["totalPriceSet"]["shopMoney"]["amount"]) for p in ps)
    prod = Counter()
    for p in ps:
        for li in p["lineItems"]["nodes"]:
            prod[li["title"]] += li["quantity"]
    return {"desde": LANCAMENTO, "pedidos": len(ps), "receita": round(rec, 2),
            "ticket_medio": round(rec / len(ps), 2) if ps else 0,
            "clientes": len({(p.get("customer") or {}).get("id") for p in ps if p.get("customer")}),
            "top_produtos": [{"nome": k, "qtd": v} for k, v in prod.most_common(5)]}


def main():
    pedidos = seguro("shopify", shopify_pedidos)
    dados = {
        "gerado_em": AGORA.isoformat(), "janela_dias": DIAS, "demo": False,
        "loja": processar_loja(pedidos) if pedidos is not None else None,
        "lancamento": loja_lancamento(pedidos) if pedidos is not None else None,
        "anuncios": seguro("meta", meta_campanhas),
        "trafego": seguro("ga4", ga4_trafego),
        "instagram": seguro("instagram", instagram),
        "facebook": seguro("facebook", facebook),
        "tiktok": seguro("tiktok", tiktok),
        "youtube": seguro("youtube", youtube),
        "sessoes": seguro("shopify_sessoes", shopify_sessoes),
    }
    os.makedirs(os.path.dirname(SAIDA), exist_ok=True)
    bruto = json.dumps(dados, ensure_ascii=False).encode()
    senha = os.getenv("DASH_SENHA")
    if senha:  # o site é público: os dados dos clientes vão criptografados
        bruto = json.dumps(criptografar(bruto, senha)).encode()
    with open(SAIDA, "wb") as f:
        f.write(bruto)
    log(f"OK → {SAIDA} ({'criptografado' if senha else 'SEM senha — use só localmente'})")


def criptografar(dados: bytes, senha: str) -> dict:
    """AES-256-GCM com chave derivada da senha (PBKDF2, 200 mil iterações).
    O painel descriptografa no próprio aparelho com a mesma senha."""
    import base64, secrets
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    sal, iv = secrets.token_bytes(16), secrets.token_bytes(12)
    chave = PBKDF2HMAC(hashes.SHA256(), 32, sal, 200_000).derive(senha.encode())
    b64 = lambda b: base64.b64encode(b).decode()
    return {"cripto": "aes-gcm", "sal": b64(sal), "iv": b64(iv), "dados": b64(AESGCM(chave).encrypt(iv, dados, None))}


if __name__ == "__main__":
    main()
