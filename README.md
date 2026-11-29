# KCO Dash — PUMP THE JAM

Painel de vendas, clientes e tráfego pago. É um web app instalável que funciona no Mac (Dock), no iPhone e no iPad.
**Não gasta token do Claude.** Um robô em Python roda sozinho no GitHub Actions a cada hora, busca os dados nas APIs oficiais e publica o painel no GitHub Pages.

```
Shopify ─┐
Meta Ads ├─▶ coletor/coletar.py (GitHub Actions, de hora em hora) ─▶ dados/dados.json (criptografado) ─▶ index.html (app)
GA4 ─────┘
```

## 1. Subir para o GitHub
1. Crie o repositório `kcooyakawa/kco-dash`. Ele pode ser público, porque os dados vão criptografados.
2. Envie esta pasta para o repositório.
3. Vá em **Settings → Pages → Source: GitHub Actions**.

## 2. Senha do painel (obrigatória)
Em **Settings → Secrets and variables → Actions → New repository secret**, crie `DASH_SENHA` com uma senha forte.
Os dados dos clientes (nomes e e-mails) são criptografados com AES-256 antes de serem publicados. Só quem tem a senha consegue abrir.

## 3. Conectar a Shopify
1. No admin da Shopify, vá em **Configurações → Apps → Desenvolver apps → Criar app** e dê o nome "KCO Dash".
2. Em **Escopos da Admin API**, marque `read_orders`, `read_customers` e `read_products`. Depois instale o app.
3. Copie o **token de acesso da Admin API**. Ele só aparece uma vez.
4. Crie dois secrets: `SHOPIFY_LOJA` = `sualoja.myshopify.com` e `SHOPIFY_TOKEN` = o token.

> Pedidos com mais de 60 dias exigem o escopo `read_all_orders`, que você pede no mesmo app.

## 4. Conectar a Meta Ads
1. No **business.facebook.com**, vá em **Configurações do negócio → Usuários → Usuários do sistema → Adicionar** (função Administrador).
2. Em **Atribuir ativos**, escolha a conta de anúncios com acesso "Ver desempenho".
3. Clique em **Gerar token**, escolha (ou crie) um app e marque os escopos `ads_read` e `read_insights`. Defina o token como sem expiração.
4. Crie dois secrets: `META_TOKEN` = o token e `META_CONTA_ANUNCIOS` = `act_` + o ID da conta de anúncios.

## 5. Conectar o GA4 (opcional)
1. No Google Cloud, ative a **Google Analytics Data API**, crie uma **conta de serviço** e baixe a chave em JSON.
2. No GA4, vá em **Administrador → Gerenciamento de acesso à propriedade** e adicione o e-mail da conta de serviço como Leitor.
3. Crie dois secrets: `GA4_PROPRIEDADE` = o ID numérico da propriedade e `GA4_CREDENCIAIS_JSON` = o conteúdo inteiro do JSON.

## 5b. Conectar o Instagram
1. O Instagram precisa ser conta **profissional** e estar ligado a uma Página do Facebook no mesmo Business.
2. No usuário do sistema da Meta (passo 4), atribua também a **Página** e a **conta do Instagram**, e gere o token com os escopos extras `instagram_basic`, `instagram_manage_insights`, `pages_show_list` e `pages_read_engagement`.
3. Crie o secret `IG_CONTA` = o ID da conta do Instagram Business (aparece em Configurações do negócio → Contas do Instagram).

## 5c. Facebook (Página)
Usa o mesmo `META_TOKEN`. Atribua a Página ao usuário do sistema e crie o secret `FB_PAGINA` = ID da Página.

## 5d. TikTok
1. Em developers.tiktok.com crie um app com o produto **Login Kit + Display API** (escopos `user.info.basic`, `user.info.stats`, `video.list`).
2. Faça o login uma vez com a conta da loja para obter o `refresh_token` (vale 1 ano).
3. Secrets: `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `TIKTOK_REFRESH_TOKEN`.

## 5e. Sessões da loja (Shopify)
No app "KCO Dash" da Shopify (passo 3), marque também o escopo `read_reports`. As sessões aparecem na aba Site.

## 6. Rodar e instalar
- Vá em **Actions → Atualizar KCO Dash → Run workflow** pra fazer a primeira coleta. Depois disso ele atualiza sozinho a cada hora.
- Abra `https://kcooyakawa.github.io/kco-dash/`.
- **Mac:** no Safari, vá em Arquivo → Adicionar ao Dock.
- **iPhone/iPad:** no Safari, toque em Compartilhar → Adicionar à Tela de Início.

O painel só mostra números reais. Aba sem conexão aparece como "Ainda não conectado".

## Rodar no seu Mac (opcional)
```bash
pip3 install -r requirements.txt
export SHOPIFY_LOJA=... SHOPIFY_TOKEN=...   # e os outros, se quiser
python3 coletor/coletar.py && python3 -m http.server 8000
# abra http://localhost:8000
```

## Arquivos
- `index.html` — o app inteiro (telas, gráficos, filtros). Não tem dependências externas.
- `coletor/coletar.py` — busca os dados nas APIs e gera o `dados.json`.
- `.github/workflows/atualizar.yml` — agenda que roda a coleta de hora em hora.
