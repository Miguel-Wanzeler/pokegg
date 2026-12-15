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
  `/api/pokemon/{nome}`, `/api/counter/{nome}`, `POST /api/time`, `/api/saude`,
  `/api/sprite/{id}.png` e `/api/sprite-animado/{id}.gif` (só ids do roster,
  cache em disco); serve o front estático, com gzip. Sem `/docs` público.
  Nome fora do roster da Regulation é 404 em detalhe/counter/time — Pokémon
  ilegal não entra nem salvo. Busca aceita nome de jogador ("Mr. Mime",
  "Rotom Wash", "indeedee").
- `backend/logic.py` — lógica pura e testável: multiplicador de tipo,
  fraquezas/resistências, ranking de counter (STAB super efetivo + resistir
  ao STAB do alvo + velocidade/ataque), análise de time (buracos de tipo e
  cobertura ofensiva de STAB) e papel derivado dos stats base.
- `backend/pokedex.py` — dados da [PokéAPI](https://pokeapi.co) (grátis, sem
  chave) com cache em disco (`backend/data_cache/`, TTL de 7 dias,
  `POKEGG_CACHE_TTL`/`POKEGG_CACHE_DIR`) e seed versionado em
  `backend/data_seed/` (288 Pokémon do roster + 18 tipos). Ordem de leitura:
  seed sobreposto pelo cache fresco → rede só para entrada do roster que
  faltar, gravando cache. Cache de roster antigo nunca esconde o seed novo
  nem vaza Pokémon ilegal. Visita normal nunca bate na PokéAPI.
- `backend/roster.json` — roster completo da Regulation M-D: 254 espécies +
  34 formas = 288 entradas (fontes e conferência anotadas no arquivo).
  Mega Evolução é forma de batalha e fica fora; a espécie base está dentro.
- `backend/meta.json` — meta curado manual (ver abaixo).
- `backend/auth.py` — login e times salvos em SQLite local
  (`backend/data/pokegg.sqlite3`, fora do git; `POKEGG_DB_PATH` para volume
  persistente). Senha com Argon2id (m=64 MiB, t=3, p=4); sessão opaca por
  cookie `__Host-` httpOnly + SameSite=Lax (7 dias), guardando só o HMAC do
  token (`POKEGG_SESSION_SECRET`, obrigatório em produção/Railway; sem ele,
  fallback de desenvolvimento rotulado). Login não vaza se o e-mail existe.
  2FA TOTP opcional com códigos de recuperação, sessões/aparelhos listáveis
  e revogáveis, troca de senha e exclusão revogando tudo (cascade).
  **Sessão opaca vs JWT: decisão documentada em
  `docs/DECISAO-AUTENTICACAO.md`** (web same-site com estado no servidor
  ganha revogação instantânea; JWT fica para um futuro app/API).
- `backend/email_envio.py` — confirmação de e-mail e recuperação de senha
  prontas para provedor SMTP via env (`POKEGG_SMTP_*` + `POKEGG_PUBLIC_URL`);
  sem credencial nada é enviado e as respostas são genéricas (sem enumerar
  contas). Links levam o token no fragmento (`#token=`), fora de access log.
- `backend/backup.py` — backup consistente do SQLite (API de backup +
  integrity_check + retenção); agendar no volume e testar restauração.
- `backend/seguranca.py` — headers (CSP, HSTS, COOP/CORP, nosniff,
  X-Frame-Options, Referrer-Policy, Permissions-Policy, Cache-Control),
  rate limiting por IP real do visitante (API geral 180/min,
  login/2FA/excluir conta/trocar senha 10/5min, cadastro 10/h, e-mail
  5/h, sprite 900/min; em memória por instância, com `Retry-After`, poda
  de chaves e trava progressiva por conta também na confirmação de
  senha), teto de corpo (413), 422 sem ecoar a senha e CSRF em camadas
  (SameSite=Lax + Origin + Sec-Fetch-Site + corpo só JSON). No Railway o
  edge sobrescreve `X-Real-IP`/`X-Forwarded-For` e o IP real vem deles
  automaticamente (`POKEGG_TRUST_PROXY=1/0` força fora dele) — o último
  IP do XFF é hop interno, não o visitante. Rede privada/TCP proxy não
  passa pelo edge: só serviços confiáveis no ambiente.
- `frontend/` — HTML/CSS/JS puro, mobile-first, tema escuro estilo JungleGG:
  `index.html` (meta + busca), `pokemon.html`, `counter.html`, `time.html`
  (salvar/abrir/excluir times quando logado; sem conta funciona igual),
  `login.html` (entrar/criar conta, 2FA, sessões, trocar senha, exportar
  dados, excluir conta), `recuperar.html`, `privacidade.html`,
  `termos.html`, `.well-known/security.txt`. Sprite externo que falhar cai
  para `img/sem-sprite.svg` (placeholder local).
- `backend/seed.py` — regenera o seed a partir da PokéAPI
  (`python backend/seed.py`): reaproveita o que já está no seed/cache, só
  busca o que falta e, se faltar alguém, sai com erro sem sobrescrever.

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

Cadastro com e-mail + senha (mín. 8 caracteres, senhas comuns recusadas)
em `/login.html`. Logado, o montador ganha "Salvar time" e a lista de
times salvos (abrir/excluir, até 50 por usuário, isolados por conta).
Na página da conta: trocar senha, 2FA TOTP opcional, sessões/aparelhos
com revogação individual, "sair de todos", exportar dados (LGPD) e
excluir conta. **Checklist Railway:** `POKEGG_SESSION_SECRET` forte
(mín. 32 — sem ele o app **não sobe** no Railway, de propósito),
`POKEGG_DB_PATH` em volume persistente, backup agendado
(`backend/backup.py`) com cópia fora do volume e teste de restauração,
cache de sprites em volume se quiser persistir, TCP proxy desligado e
só serviços confiáveis no ambiente. `POKEGG_ENV=production`, cookie
Secure/`__Host-` e confiança no proxy ligam sozinhos no Railway (ver
`.env.example`). Dependências pinadas + CI (pytest + pip-audit) +
Dependabot semanal. **Pendência que depende do Miguel:** provedor de
e-mail (conta SMTP + domínio com SPF/DKIM) para ligar confirmação e
recuperação de senha — a estrutura está pronta e sem credencial nada
é enviado; até lá, perder a senha pode significar perder a conta.

## Próximos passos

- Ligar provedor de e-mail (estrutura pronta) e agendar backup.
- Conferir nome final sem marca registrada.
- Comparador 1v1 e calculadora de dano simplificada.
- SEO por Pokémon, Cloudflare Analytics, vídeos curtos de counter.
- GitHub + deploy (Railway) — dependem de aprovação do Miguel.
- EN depois do pt-BR, reaproveitando o i18n do JungleGG.
