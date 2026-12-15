# PokeGG — meta, counter e time do Champions em 30 segundos

Fan app gratuito em pt-BR para quem joga Pokémon Champions/VGC: meta da
Regulation atual, "qual Pokémon countera esse?", montador de time com
buracos de tipo e guia de 30 segundos por Pokémon. Nome de trabalho —
sem marca Pokémon no nome/logo, com aviso de não-afiliação em todas as
páginas. **Sem afiliação com Nintendo, Creatures Inc. ou GAME FREAK inc.**

## Como rodar

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn backend.main:app --reload
# abrir http://127.0.0.1:8000
```

Testes: `.venv/bin/pip install pytest && .venv/bin/python -m pytest -q`
e `node --check frontend/js/*.js`.

## Arquitetura (igual JungleGG)

- `backend/main.py` — FastAPI: `/api/meta`, `/api/pokemon` (busca `?q=`),
  `/api/pokemon/{nome}`, `/api/counter/{nome}`, `POST /api/time`, `/api/saude`;
  serve o front estático.
- `backend/logic.py` — lógica pura e testável: multiplicador de tipo,
  fraquezas/resistências, ranking de counter (STAB super efetivo + resistir
  ao STAB do alvo + velocidade/ataque), análise de time (buracos de tipo e
  cobertura ofensiva de STAB) e papel derivado dos stats base.
- `backend/pokedex.py` — dados da [PokéAPI](https://pokeapi.co) (grátis, sem
  chave) com cache em disco (`backend/data_cache/`, TTL de 7 dias,
  `POKEGG_CACHE_TTL`/`POKEGG_CACHE_DIR`) e seed versionado em
  `backend/data_seed/` (90 Pokémon do roster + 18 tipos). Ordem de leitura:
  cache fresco → seed → rede uma vez gravando cache. Visita normal nunca
  bate na PokéAPI.
- `backend/roster.json` — roster competitivo de trabalho (não é a lista
  oficial completa da Regulation; ampliar conferindo a lista oficial).
- `backend/meta.json` — meta curado manual (ver abaixo).
- `backend/auth.py` — login e times salvos em SQLite local
  (`backend/data/pokegg.sqlite3`, fora do git; `POKEGG_DB_PATH` para volume
  persistente). Senha com Argon2id; sessão por cookie httpOnly + SameSite=Lax
  (7 dias), guardando só o HMAC do token (`POKEGG_SESSION_SECRET`, obrigatório
  com `POKEGG_ENV=production`; sem ele, fallback de desenvolvimento rotulado).
  Login não vaza se o e-mail existe. Exclusão de conta apaga sessões e times.
- `backend/seguranca.py` — headers (CSP, HSTS, COOP/CORP, nosniff,
  X-Frame-Options, Referrer-Policy, Permissions-Policy, Cache-Control),
  rate limiting por IP (API geral 180/min, login 10/5min, cadastro 10/h;
  em memória por instância) e recusa de POST/DELETE com Origin estranha.
- `frontend/` — HTML/CSS/JS puro, mobile-first, tema escuro estilo JungleGG:
  `index.html` (meta + busca), `pokemon.html`, `counter.html`, `time.html`
  (salvar/abrir/excluir times quando logado; sem conta funciona igual),
  `login.html` (entrar/criar conta/excluir conta), `privacidade.html`,
  `termos.html`, `.well-known/security.txt`. Sprite externo que falhar cai
  para `img/sem-sprite.svg` (placeholder local).
- `backend/seed.py` — regenera o seed a partir da PokéAPI
  (`python backend/seed.py`), ex.: ao ampliar o roster.

## Como atualizar o meta manual

Uso/win rate **não tem fonte automática permitida** (sem API oficial do
Champions), então o meta é curado à mão em `backend/meta.json`, 1x por
semana:

1. Leia uma fonte pública de estatísticas da Regulation vigente e anote
   data da leitura.
2. Atualize `uso_pct`/`win_pct`/`leitura` só dos Pokémon lidos de verdade;
   quem não foi lido fica `null` e a página mostra "sem leitura ainda" —
   nunca invente número.
3. Atualize `atualizado_em`, `fonte` e, quando a Regulation virar,
   `regulation`/`periodo`.

Leitura atual: Regulation M-D (02/12/2026–03/03/2027), números de
13–14/12/2026 (Rillaboom ~49% de uso, Heatran ~32%, Metagross ~4,3%…).

## Conta e times salvos

Cadastro com e-mail + senha (mín. 8 caracteres) em `/login.html`. Logado, o
montador ganha "Salvar time" e a lista de times salvos (abrir/excluir, até
50 por usuário, isolados por conta). **Pendências pré-produção:** confirmação
de e-mail e recuperação de senha (hoje, perder a senha = perder a conta),
`POKEGG_SESSION_SECRET` + `POKEGG_COOKIE_SECURE=1` + `POKEGG_ENV=production`
no servidor (ver `.env.example`), volume persistente para o SQLite, backup do
banco e CI (Dependabot já configurado em `.github/dependabot.yml`).

## Próximos passos

- Confirmação de e-mail + recuperação de senha.
- Conferir nome final sem marca registrada e lista oficial do roster M-D.
- Comparador 1v1 e calculadora de dano simplificada.
- SEO por Pokémon, Cloudflare Analytics, vídeos curtos de counter.
- GitHub + deploy (Railway) — dependem de aprovação do Miguel.
- EN depois do pt-BR, reaproveitando o i18n do JungleGG.
