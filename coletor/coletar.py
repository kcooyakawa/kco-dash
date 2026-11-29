"""
KCO Dash — coletor de dados
Roda no GitHub Actions (ou no seu Mac) e gera dados/dados.json para o painel.
Não usa IA nem tokens do Claude: só as APIs oficiais da Shopify, Meta e Google.

Variáveis de ambiente (GitHub Secrets):
  SHOPIFY_LOJA          ex: pumpthejam.myshopify.com
  SHOPIFY_TOKEN         token do app personalizado (Admin API)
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
SAIDA = os.path.join(os.path.dirname(__file__), "..", "dados", "dados.json")
TECIDOS = ("Quality", "Prime", "Pima")
TAMANHOS = ("P", "M", "G", "GG", "XGG")


def log(msg):
    print(f"[kco-dash] {msg}", file=sys.stderr)


# ---------------------------------------------------------------- Shopify
def shopify_pedidos():
    loja, token = os.getenv("SHOPIFY_LOJA"), os.getenv("SHOPIFY_TOKEN")
    if not (loja and token):
        log("Shopify sem credenciais — pulando")
        return None
    url = f"https://{loja}/admin/api/2025-10/graphql.json"
    q = """
    query($cursor:String,$q:String){
      orders(first:100, after:$cursor, query:$q, sortKey:CREATED_AT){
        pageInfo{hasNextPage endCursor}
        nodes{
          id createdAt displayFinancialStatus
          totalPriceSet{shopMoney{amount}}
          discountCodes
          customer{id email firstName lastName createdAt numberOfOrders}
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
    log(f"Shopify: {len(pedidos)} pedidos")
    return pedidos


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
    r = cliente.run_report(RunReportRequest(
        property=f"properties/{prop}",
        dimensions=[Dimension(name="sessionSource")],
        metrics=[Metric(name="sessions"), Metric(name="addToCarts"), Metric(name="ecommercePurchases")],
        date_ranges=[DateRange(start_date=f"{DIAS}daysAgo", end_date="today")]))
    fontes = [{"fonte": row.dimension_values[0].value,
               "sessoes": int(row.metric_values[0].value),
               "carrinho": int(row.metric_values[1].value),
               "compras": int(row.metric_values[2].value)} for row in r.rows]
    return {"fontes": sorted(fontes, key=lambda f: -f["sessoes"])[:12],
            "sessoes": sum(f["sessoes"] for f in fontes),
            "carrinho": sum(f["carrinho"] for f in fontes)}


def seguro(nome, fn):
    try:
        return fn()
    except Exception as e:  # um serviço com erro não derruba o painel
        log(f"ERRO em {nome}: {e}")
        return None


def main():
    pedidos = seguro("shopify", shopify_pedidos)
    dados = {
        "gerado_em": AGORA.isoformat(), "janela_dias": DIAS, "demo": False,
        "loja": processar_loja(pedidos) if pedidos is not None else None,
        "anuncios": seguro("meta", meta_campanhas),
        "trafego": seguro("ga4", ga4_trafego),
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
