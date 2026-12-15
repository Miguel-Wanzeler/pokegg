# Decisão de autenticação: sessão opaca (não JWT) — 2026-12-15

## Contexto

PokeGG é um app web same-site: o front e a API vivem na mesma origem,
o navegador é o único cliente, e já existe estado no servidor (SQLite
com contas e times). O Miguel pediu reavaliação completa incluindo
JWT. Esta é a comparação honesta e a decisão.

## O que roda hoje

- Token de sessão **opaco**: 256 bits aleatórios (`secrets.token_urlsafe(32)`),
  cookie `__Host-pokegg_sessao` em HTTPS (Secure + Path=/ + sem Domain,
  o que impede subdomínio irmão de plantar o cookie), HttpOnly,
  SameSite=Lax, validade absoluta de 7 dias e idle de 48h sem uso, máx. 20 sessões/conta.
- No banco vai só o **HMAC-SHA256** do token com segredo do ambiente
  (`POKEGG_SESSION_SECRET`, obrigatório e ≥32 chars fora de
  `POKEGG_ENV=development` explícito — deploy sem segredo em qualquer
  hospedagem é recusado):
  vazar o banco não entrega sessão utilizável.
- **Revogação instantânea**: logout, trocar senha, excluir conta,
  "sair de tudo" e revogar um aparelho específico apagam a linha e o
  token morre na hora.
- Senha Argon2id m=64 MiB, t=3, p=4 (perfil RFC 9106, acima do mínimo
  OWASP m=19 MiB/t=2/p=1), hash falso p/ e-mail inexistente (tempo
  igual), trava de senha por par (conta, IP) + teto de conta,
  rate limit por IP real persistido no banco nos baldes sensíveis,
  teto de hashes simultâneos, senhas novas com mín. 10 e recusadas se
  comuns/derivadas do e-mail (inclusive no reset).
- 2FA TOTP opcional (RFC 6238, anti-replay por contador, códigos de
  recuperação com hash, desafio pós-senha de 10 min/5 tentativas,
  segredo criptografado em repouso e trava acumulada por conta no
  banco: login com senha certa não zera o chute de código).
- Cadastro sem sessão e sem enumerar e-mail; com provedor de e-mail
  ativo, login só após confirmar (docs/EMAIL.md).

## JWT resolveria o quê aqui?

JWT (access curto + refresh rotativo com detecção de reuso) brilha
quando **vários serviços** precisam validar identidade sem consultar
um banco central, ou quando um **app nativo/API pública** precisa de
credencial Bearer. Nada disso existe hoje:

| Critério | Sessão opaca atual | JWT access+refresh |
|---|---|---|
| Revogação (logout, troca de senha, aparelho roubado) | Instantânea, apagar a linha | Access vale até expirar; revogar exige denylist (volta o estado) ou access curtíssimo + refresh revogável (que é uma sessão opaca com outro nome) |
| Vazamento do banco | Só HMACs: nada utilizável | Refresh precisa ir hasheado igual; access não está no banco, mas a chave de assinatura vira o segredo crítico |
| Erros clássicos | Poucos: token aleatório, comparação por hash | Algoritmo (`none`, confusão RS256/HS256), `aud`/`iss`/`exp` mal validados, chave fraca, token em `localStorage` (XSS lê) |
| XSS | Cookie HttpOnly: script não lê o token | Se for cookie HttpOnly, igual; se for Bearer no JS, pior |
| CSRF | SameSite=Lax + Origin + Sec-Fetch-Site + JSON-only | Cookie: igual. Bearer: imune, mas aí o token mora no JS |
| Escala | 1 consulta indexada por requisição autenticada | Validação local sem banco — irrelevante numa instância só |
| Complexidade | Já implementado e testado | Rotação, detecção de reuso, família de tokens, JWKS/rotação de chave: superfície nova sem cliente que precise |

Trocar por JWT aqui seria moda, não segurança: o refresh token
rotativo revogável **é** a sessão opaca atual, e o access token só
adicionaria uma janela irrevogável e uma chave de assinatura para
proteger.

## Quando revisitar (deixado pronto)

Se surgir app nativo ou API para terceiros, o caminho certo é
**adicionar** um fluxo, sem mexer no cookie web:

1. Access token JWT curto (5–15 min), assimétrico (EdDSA/ES256),
   `iss`/`aud`/`exp`/`sub` validados, chave pública via JWKS com
   rotação; nunca HS256 com segredo compartilhado entre serviços.
2. Refresh token **opaco** rotativo, hasheado no banco (reaproveita
   `sessoes`), com detecção de reuso: refresh antigo reapresentado
   revoga a família inteira.
3. Escopos mínimos por cliente; o cookie web continua como está.

A camada `backend/auth.py` já isola criação/validação/revogação de
sessão, então esse fluxo entra sem reescrever o resto.

## Lacunas conhecidas e dependências do Miguel

- **E-mail**: confirmação e recuperação estão implementadas e prontas
  para provedor via env (`POKEGG_SMTP_*` + `POKEGG_PUBLIC_URL`, ver
  `backend/email_envio.py`); sem credencial nada é enviado. Ao ligar:
  testar entrega, SPF/DKIM/DMARC do domínio remetente e só depois
  considerar `POKEGG_EXIGIR_EMAIL_CONFIRMADO=1`. Sem e-mail confirmado,
  cadastro duplicado responde 409 genérico, mas o status ainda permite
  enumerar se um e-mail tem conta (limite inerente sem confirmação);
  login não enumera (resposta e tempo iguais).
- **Backup**: `backend/backup.py` faz cópia consistente com
  integrity_check e retenção; falta agendar no Railway (cron no mesmo
  volume), copiar para fora do volume e testar restauração.
- **Railway**: confiar nos headers do edge pressupõe só serviços
  confiáveis no ambiente e TCP proxy desligado (rede privada não
  passa pelo edge e pode forjar `X-Real-IP`). `POKEGG_DB_PATH` precisa
  estar em volume persistente e `POKEGG_SESSION_SECRET` forte definido.
- **Sem captcha pago**: a defesa é rate limit persistente por IP +
  teto global de cadastros + honeypot + domínios descartáveis
  recusados + confirmação de e-mail quando o provedor ligar. A trava
  de senha é por (conta, IP) com teto de conta de 50 falhas/h: um
  atacante de um IP não tranca a vítima, e trancar custa 50
  tentativas/h (troca consciente contra credential stuffing e DoS).
  Se houver abuso real, captcha gratuito (Turnstile/hCaptcha) é o
  próximo passo.
- **Dependências**: diretas pinadas, Dependabot semanal, CI com
  pytest + pip-audit (limpo em 2026-12-15). Transitivas não estão em
  lockfile com hashes — aceitável neste tamanho, revisitar se crescer.
