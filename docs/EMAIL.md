# E-mail de confirmação e recuperação — o que o Miguel cadastra

O código já está pronto (`backend/email_envio.py`, presets via env).
**Nada é enviado nem simulado sem provedor configurado.** O que falta
é só cadastro externo do Miguel — este documento é o passo a passo.

## O pré-requisito honesto: um domínio seu

Provedor gratuito de e-mail transacional exige **domínio próprio
verificado** (registros DNS SPF/DKIM provando que o domínio é seu).
O subdomínio `pokegg-production.up.railway.app` não serve: o DNS dele
é do Railway, não seu. Sem domínio, as opções são:

1. **Registrar um domínio** (ex.: no Registro.br ou Cloudflare
   Registrar; é o único custo, anual) e seguir um dos roteiros abaixo.
   O domínio também serve depois para o site sair do `up.railway.app`.
2. **Continuar sem provedor por enquanto** — mitigação atual, honesta:
   a conta nasce **não confirmada** (a tela avisa), pode entrar e
   salvar times, mas **não há recuperação de senha**. Quando o
   provedor ligar, toda conta não confirmada passa a precisar
   confirmar pelo link antes de logar — inclusive quem tiver
   cadastrado e-mail alheio perde o acesso, e o dono do e-mail
   recupera a conta pela caixa de entrada. Conta que nunca confirmar
   em 7 dias (com provedor ativo) é apagada e libera o e-mail.

Não use Gmail pessoal com senha de app como remetente: mistura sua
conta pessoal com o site, tem limites baixos e risco de bloqueio da
conta por envio automatizado.

## Opção A (recomendada): Resend — grátis, 3.000/mês, 100/dia

Limites do plano gratuito conferidos em dez/2026 (confira em
resend.com/pricing antes, plano pode mudar): 3.000 e-mails/mês,
máx. 100/dia, sem cobrança ao estourar (o envio pausa).

1. Crie a conta em resend.com e ative o 2FA dela.
2. **Domains → Add Domain**: seu domínio (pode ser um subdomínio só
   de envio, ex.: `avisos.seudominio.com.br`). O Resend mostra os
   registros DNS (SPF/MX de retorno e DKIM) — cadastre **exatamente
   como mostrados** no DNS do domínio e clique em verificar.
   Costuma verificar em minutos; pode levar até 72h.
3. **API Keys → Create API Key**: permissão só de envio (*Sending
   access*), restrita ao domínio verificado. Copie a chave (`re_...`)
   — ela aparece uma vez só.
4. No Railway (variáveis do serviço PokeGG), defina:

   ```
   POKEGG_EMAIL_PROVIDER=resend
   POKEGG_PUBLIC_URL=https://pokegg-production.up.railway.app
   POKEGG_SMTP_FROM=PokeGG <conta@seudominio.com.br>
   POKEGG_SMTP_PASSWORD=<a API key re_...>
   ```

   (`POKEGG_SMTP_USER` vazio: o preset já usa o usuário `resend`.)

## Opção B: Brevo — grátis, 300/dia

Plano gratuito conferido em dez/2026: 300 e-mails/dia, SMTP incluso,
conta passa por aprovação antes de enviar.

1. Crie a conta em brevo.com e aguarde a aprovação de envio.
2. **Settings → Senders, Domains, IPs → Domains**: adicione seu
   domínio e autentique (código Brevo + DKIM + DMARC no DNS).
   Crie um remetente no domínio, ex.: `conta@seudominio.com.br`.
3. **Settings → SMTP & API → SMTP → Generate a new SMTP key**
   (é a *SMTP key*, não a API key).
4. No Railway:

   ```
   POKEGG_EMAIL_PROVIDER=brevo
   POKEGG_PUBLIC_URL=https://pokegg-production.up.railway.app
   POKEGG_SMTP_FROM=PokeGG <conta@seudominio.com.br>
   POKEGG_SMTP_USER=<e-mail da sua conta Brevo>
   POKEGG_SMTP_PASSWORD=<a SMTP key>
   ```

## SMTP manual (qualquer outro provedor)

Sem `POKEGG_EMAIL_PROVIDER`, defina `POKEGG_SMTP_HOST`,
`POKEGG_SMTP_PORT` (587 STARTTLS ou 465 com `POKEGG_SMTP_SSL=1`),
`POKEGG_SMTP_USER`, `POKEGG_SMTP_PASSWORD`, `POKEGG_SMTP_FROM` e
`POKEGG_PUBLIC_URL`. Ver `.env.example`.

## Como testar depois de ligar (antes de divulgar)

1. Cadastre uma conta nova com um e-mail seu: a resposta **não** cria
   sessão; o login responde pedindo confirmação e o link chega no
   e-mail (confira spam na primeira vez).
2. Abra o link → "E-mail confirmado" → entre normalmente.
3. Teste "Esqueci minha senha" e o reset completo.
4. Cadastre de novo o mesmo e-mail: a tela responde igualzinho
   (não enumera conta) e o dono recebe o aviso por e-mail.
5. Contas criadas **antes** de o provedor ligar: nascem/ficam não
   confirmadas e vão precisar confirmar no próximo login (botão
   "Reenviar e-mail de confirmação" na tela de login). Avise quem já
   tiver conta, se houver alguém além de você.

## Comportamento com provedor ativo (resumo)

- Cadastro: sem sessão, resposta idêntica exista ou não a conta;
  link de confirmação (24h, uso único) para conta nova; aviso para o
  dono se o e-mail já tinha conta.
- Login: só depois de confirmar (403 com botão de reenvio).
- Reenvio de confirmação e recuperação: resposta sempre genérica,
  cooldown de 15 min por conta, rate limit por IP.
- Conta não confirmada há mais de 7 dias é apagada (libera o e-mail).
