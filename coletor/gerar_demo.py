"""Gera dados/demo.json com números fictícios para testar o visual do painel."""
import json, os, random
from datetime import date, timedelta

random.seed(7)
hoje = date.today()
dias = [hoje - timedelta(days=i) for i in range(89, -1, -1)]
estampas = ["Fita K7 Neon", "Eurodance 95", "Fliperama Chrome", "Walkman Sunset", "Disco Globe P",
            "Tamagotchi Love", "VHS Rewind", "Pump The Jam Classic", "Rádio FM 98", "Patins Roller"]
serie, ads_serie = [], []
for i, d in enumerate(dias):
    base = 6 + i * 0.06 + (4 if d.weekday() >= 4 else 0)
    ped = max(0, int(random.gauss(base, 2.5)))
    serie.append({"dia": d.isoformat(), "pedidos": ped, "receita": round(ped * random.uniform(98, 132), 2)})
    g = round(random.uniform(280, 420) + i * 2.2, 2)
    ads_serie.append({"dia": d.isoformat(), "gasto": g, "cliques": int(g * random.uniform(2.2, 3.4)),
                      "compras": max(0, int(ped * 0.55))})
receita = sum(s["receita"] for s in serie); pedidos = sum(s["pedidos"] for s in serie)
nomes = ["Ana Souza", "Bruno Lima", "Carla Mendes", "Diego Rocha", "Elisa Prado", "Felipe Ito", "Gabi Nunes",
         "Hugo Tanaka", "Iara Costa", "João Pires", "Kaio Alves", "Lara Moraes", "Marcos Viana", "Nina Sato",
         "Otávio Reis", "Paula Dias", "Rafa Gomes", "Sofia Kato", "Tiago Melo", "Vivi Ramos"]
clientes = []
for i, n in enumerate(nomes * 3):
    h = random.choice([1, 1, 1, 1, 2, 2, 3, 4, 5])
    sem = random.randint(1, 120)
    seg = "Fã" if h >= 3 else "Recorrente" if h == 2 else "Sumido" if sem > 60 else "Novo"
    clientes.append({"nome": n if i < 20 else f"{n.split()[0]} {chr(65 + i % 26)}.", "email": f"cliente{i}@email.com",
                     "pedidos": h, "total_historico": h, "gasto": round(h * random.uniform(100, 150), 2),
                     "dias_sem_comprar": sem, "segmento": seg,
                     "ultima": (hoje - timedelta(days=sem)).isoformat()})
clientes.sort(key=lambda c: -c["gasto"])
camps = []
for nome, g, roas in [("Black Friday Retrô", 3200, 4.1), ("Remarketing Carrinho", 1400, 6.3),
                      ("Lançamento Eurodance 95", 2100, 2.7), ("Público Frio Anos 90", 2600, 1.4),
                      ("Stories Flashback Party", 900, 2.2)]:
    imp = int(g * random.uniform(90, 140)); cli = int(imp * random.uniform(0.011, 0.025))
    rec = g * roas; comp = int(rec / 118)
    camps.append({"nome": nome, "gasto": g, "impressoes": imp, "cliques": cli, "carrinho": comp * 4,
                  "compras": comp, "receita": round(rec, 2), "ctr": round(100 * cli / imp, 2),
                  "cpc": round(g / cli, 2), "roas": roas})
demo = {
    "gerado_em": f"{hoje.isoformat()}T12:00:00+00:00", "janela_dias": 90, "demo": True,
    "loja": {
        "kpis": {"receita": round(receita, 2), "pedidos": pedidos, "ticket_medio": round(receita / pedidos, 2),
                 "clientes": 412, "recorrentes": 97},
        "serie_diaria": serie,
        "top_produtos": [{"nome": e, "qtd": q} for e, q in zip(estampas, [142, 118, 103, 88, 76, 61, 55, 47, 39, 28])],
        "tecidos": {"Quality": 384, "Prime": 251, "Pima": 122},
        "tamanhos": {"P": 88, "M": 231, "G": 246, "GG": 142, "XGG": 50},
        "cupons": [{"codigo": "BLACKJAM", "usos": 96, "receita": 10450.0}, {"codigo": "VOLTA10", "usos": 41, "receita": 4380.0},
                   {"codigo": "FLASHBACK", "usos": 27, "receita": 3010.0}, {"codigo": "PRIMEIRA", "usos": 19, "receita": 2105.0}],
        "receita_por_origem": {"instagram": receita * .41, "facebook": receita * .18, "google": receita * .14,
                               "tiktok": receita * .09, "direto": receita * .13, "email": receita * .05},
        "clientes": clientes,
    },
    "anuncios": {"campanhas": camps, "serie_diaria": ads_serie},
    "trafego": {"sessoes": 38420, "carrinho": 2970,
                "fontes": [{"fonte": f, "sessoes": s, "carrinho": int(s * .08), "compras": int(s * .019)} for f, s in
                           [("instagram", 14200), ("facebook", 7100), ("google", 6300), ("direto", 5200), ("tiktok", 3900), ("email", 1720)]]},
}
p = os.path.join(os.path.dirname(__file__), "..", "dados", "demo.json")
json.dump(demo, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("demo ok", pedidos, round(receita))
