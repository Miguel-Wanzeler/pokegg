<div align="center">

# ⚔️ PokeGG

### Meta, counter e montador de time do Pokémon Champions — em 30 segundos

**Fan app gratuito em português para decidir rápido: o que está forte, o que countera e onde seu time está aberto.**

[![Status](https://img.shields.io/badge/status-online-brightgreen)](#)
[![Python](https://img.shields.io/badge/Python-FastAPI-3776AB?logo=python&logoColor=white)](#stack)
[![Regulation](https://img.shields.io/badge/Regulation-M--D-blue)](#o-meta-sem-inventar-número)
[![Railway](https://img.shields.io/badge/deploy-Railway-0B0D0E?logo=railway&logoColor=white)](#)
[![Cloudflare](https://img.shields.io/badge/analytics-Cloudflare-F38020?logo=cloudflare&logoColor=white)](#segurança-e-privacidade)

### [🌐 Abrir o PokeGG](https://pokegg-production.up.railway.app)

<img src="docs/assets/pokegg-home-pc.svg" alt="Página inicial do PokeGG com o meta da Regulation M-D" width="760">

</div>

---

## O que é

O **PokeGG** é a leitura rápida do competitivo de **Pokémon Champions/VGC** para quem não quer abrir cinco abas antes de montar um time:

- **Qual é o meta da Regulation atual?**
- **Quem countera esse Pokémon?**
- **Quais tipos estão furando meu time?**
- **O que eu preciso saber desse Pokémon em 30 segundos?**

Tudo em pt-BR, com sprites animados em estilo de batalha, busca tolerante ao nome que o jogador realmente digita e uma regra simples: **número só aparece quando foi lido de verdade**. Sem leitura, a tela diz “sem leitura ainda” — nada de estatística inventada para parecer completo.

> **Projeto de fã, sem afiliação:** o PokeGG não é afiliado à Nintendo, Creatures Inc., GAME FREAK inc. ou The Pokémon Company. Pokémon e os nomes dos Pokémon pertencem aos respectivos donos. Dados base: [PokéAPI](https://pokeapi.co).

## 📸 O produto

<table>
  <tr>
    <td align="center"><img src="docs/assets/pokegg-home-celular.svg" alt="Meta do PokeGG no celular" width="240"><br><strong>Meta no bolso</strong><br>Regulation M-D em pt-BR</td>
    <td align="center"><img src="docs/assets/pokegg-counter-celular.svg" alt="Counter do PokeGG no celular" width="240"><br><strong>Counter explicado</strong><br>Não só quem, mas por quê</td>
    <td align="center"><img src="docs/assets/pokegg-time-celular.svg" alt="Montador de time do PokeGG no celular" width="240"><br><strong>Montador de time</strong><br>Buracos de tipo em destaque</td>
  </tr>
  <tr>
    <td align="center" colspan="3"><img src="docs/assets/pokegg-pokemon-pc.svg" alt="Página de um Pokémon no PokeGG" width="680"><br><strong>Guia de 30 segundos</strong><br>Stats, habilidades, fraquezas e leitura rápida de cada Pokémon</td>
  </tr>
</table>

## ✨ Funcionalidades

### Meta da Regulation

- Roster completo da **Regulation M-D**: **288 entradas** — 254 espécies e 34 formas regionais ou alternativas.
- Meta curado manualmente, com data e fonte exibidas na página.
- Uso e win rate apenas onde houve leitura real; o restante fica marcado como **“sem leitura ainda”**.
- Busca por nome direto na home.

### Counter: “quem ganha disso?”

- Ranking de counters para qualquer Pokémon do roster.
- A conta combina **STAB super efetivo**, resistência ao STAB do alvo, velocidade e ataque.
- Cada card explica o motivo da recomendação — não é uma lista mágica.
- Imunidades e fraquezas ×4 são tratadas corretamente no cálculo de tipos.

### Montador de time

- Até **6 slots**, com sprite animado e aviso de Pokémon repetido.
- **Buracos de tipo:** alerta quando três ou mais membros compartilham a mesma fraqueza.
- Cobertura ofensiva de STAB e tipos ainda sem cobertura.
- Times salvos na nuvem para quem tem conta: salvar, abrir e excluir, com isolamento total entre usuários.

### Página do Pokémon

- Tipos em português, stats base com barras e habilidades.
- Fraquezas, resistências e imunidades calculadas das relações de tipo.
- **Guia de 30 segundos** rotulado como leitura prática — não como moveset oficial.
- Nomes do jeito que o jogador fala: Mr. Mime, Farfetch'd, Ho-Oh, formas regionais e outros casos especiais tratados.

### Conta

- Cadastro e login com e-mail e senha (mínimo 10 caracteres). Com
  provedor de e-mail ativo, a sessão só vem depois de confirmar o
  e-mail; sem provedor, a conta nasce não confirmada e a tela avisa
  (passo a passo do provedor gratuito em `docs/EMAIL.md`).
- Até 50 times salvos por usuário.
- **2FA TOTP opcional**, sessões por dispositivo e revogação individual.
- Exportação de dados e exclusão de conta com confirmação.

Sem conta, meta, counter e montador funcionam normalmente. A conta serve para guardar seus times.

## 📊 O meta, sem inventar número

Não existe uma API oficial pública com uso e win rate do Pokémon Champions. Por isso, o meta do PokeGG é **curado manualmente**:

1. Uma fonte pública de estatísticas da Regulation vigente é lida.
2. Data e fonte ficam registradas.
3. Só os Pokémon realmente lidos ganham número.
4. Quem não foi lido aparece como “sem leitura ainda”.

É menos chamativo do que preencher a tabela inteira — e é exatamente por isso que dá para confiar no que está lá.

## 🛠️ Stack

- **Backend:** Python + FastAPI
- **Frontend:** HTML, CSS e JavaScript puro, mobile-first
- **Banco:** SQLite com volume persistente em produção
- **Dados:** PokéAPI com seed versionado e cache em disco
- **Sprites:** servidos pelo próprio backend, com cache e fallback
- **Deploy:** Railway
- **Analytics:** Cloudflare Web Analytics, sem cookies de rastreamento

A visita normal não depende da PokéAPI estar no ar: o seed do roster vai versionado no repositório e o cache cobre o restante.

## ▶️ Como rodar localmente

```bash
git clone https://github.com/Miguel-Wanzeler/pokegg.git
cd pokegg
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
POKEGG_ENV=development .venv/bin/uvicorn backend.main:app --reload
```

Depois abra <http://127.0.0.1:8000>. O `POKEGG_ENV=development` é o
único modo em que o app sobe sem `POKEGG_SESSION_SECRET` — qualquer
deploy sem segredo forte é recusado, no Railway ou fora dele.

Para rodar os testes:

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
for f in frontend/js/*.js; do node --check "$f"; done
```

## 🔐 Segurança e privacidade

- Senhas protegidas com **Argon2id**.
- Sessão opaca em cookie `httpOnly`, `SameSite=Lax` e prefixo `__Host-` em produção.
- No banco fica apenas o HMAC do token de sessão — nunca o token puro.
- **2FA TOTP opcional** com códigos de recuperação, segredo
  criptografado no banco e trava acumulada por conta (re-login com a
  senha não zera o chute de código).
- Sessão de no máximo 7 dias e 48h sem uso.
- Rate limiting por IP real (baldes sensíveis persistidos no banco,
  restart não zera), trava de senha por conta+IP sem trancar a vítima
  de outro IP, teto global de cadastros anti-spam e anti-CSRF em camadas.
- Backup do SQLite sem dados excluídos e criptografável com chave
  própria (`backend/backup.py`, `POKEGG_BACKUP_KEY`).
- Headers de segurança, CSP restritiva, teto de tamanho de corpo e OpenAPI público desligado.
- Login sem vazar se um e-mail existe; time de outro usuário simplesmente não existe para você.
- Nenhum segredo versionado; produção se recusa a subir sem segredo de sessão forte.
- Privacidade e termos em pt-BR, pensados para a LGPD.

Assim como no Cartas Pocket, a escolha foi sessão opaca revogável em vez de JWT para a web: sair de um aparelho ou trocar a senha invalida o acesso na hora.

## 🗺️ Roadmap

- [ ] Atualização contínua do meta a cada Regulation
- [ ] Comparador 1v1 entre Pokémon
- [ ] Calculadora de dano simplificada
- [ ] Páginas por Pokémon otimizadas para busca
- [ ] Ligar provedor de e-mail em produção (código pronto, falta
  domínio + conta no provedor — `docs/EMAIL.md`)
- [ ] Versão em inglês
- [ ] Domínio próprio

## 🤝 Contribuindo

Viu um counter estranho, um nome errado ou um Pokémon faltando no roster? Abra uma issue com o nome, a Regulation e o que você esperava ver. Pull requests entram por branch e revisão — especialmente correções de dados com fonte.

---

<div align="center">

Feito no Brasil para quem joga competitivo. 🇧🇷

**[Abrir o PokeGG](https://pokegg-production.up.railway.app)**

</div>
