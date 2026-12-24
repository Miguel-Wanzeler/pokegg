"use strict";
let modo = "login"; // ou "cadastro"
let desafio2fa = null;

function postJson(caminho, corpo) {
  return api(caminho, { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(corpo) });
}
function aviso(texto) {
  const el = $("#aviso-conta");
  el.textContent = texto;
  el.hidden = !texto;
}

function alternar() {
  modo = modo === "login" ? "cadastro" : "login";
  $("#titulo").textContent = modo === "login" ? "Entrar" : "Criar conta";
  $("#enviar").textContent = modo === "login" ? "Entrar" : "Criar conta";
  $("#alternar").textContent = modo === "login"
    ? "Não tem conta? Criar conta" : "Já tem conta? Entrar";
  $("#senha").autocomplete = modo === "login" ? "current-password" : "new-password";
  $("#senha").minLength = modo === "login" ? 8 : 10;
  $("#rotulo-senha").textContent = modo === "login"
    ? "Senha" : "Senha (mínimo 10 caracteres, sem ser seu e-mail)";
  $("#erro").textContent = "";
}
$("#alternar").addEventListener("click", (ev) => { ev.preventDefault(); alternar(); });

async function tentarEntrar(email, senha) {
  const dados = await postJson("/api/auth/login", { email, senha });
  if (dados.precisa_2fa) {
    desafio2fa = dados.desafio;
    $("#form-conta").hidden = true;
    $("#form-2fa-login").hidden = false;
    $("#codigo-login").focus();
    return;
  }
  location.href = "/time.html";
}

$("#form-conta").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("#erro").textContent = "";
  $("#enviar").disabled = true;
  $("#enviar").textContent = modo === "login" ? "Entrando…" : "Criando conta…";
  const email = $("#email").value;
  const senha = $("#senha").value;
  try {
    if (modo === "cadastro") {
      // Cadastro não cria sessão nem diz se o e-mail já tinha conta
      // (anti-enumeração). Em seguida tentamos entrar: conta nova sem
      // confirmação pendente entra direto; com confirmação ativa, o
      // login pede o link do e-mail; e-mail que já tinha conta só
      // entra se a senha for a da conta existente.
      await postJson("/api/auth/cadastro",
        { email, senha, website: $("#website").value });
      try {
        await tentarEntrar(email, senha);
      } catch (e) {
        if (e.status === 403) {
          aviso("Conta criada. Confirme seu e-mail pelo link que "
            + "enviamos e depois entre. Não chegou? Reenvia abaixo.");
          $("#reenviar-publico").hidden = false;
        } else {
          aviso("Se esse e-mail ainda não tinha conta, ela foi criada. "
            + "Agora entra com seu e-mail e senha — se já tinha conta, "
            + "usa a senha dela ou recupera em \"Esqueci minha senha\".");
          if (modo === "cadastro") alternar();
        }
      }
      return;
    }
    await tentarEntrar(email, senha);
  } catch (e) {
    $("#erro").textContent = e.message;
    if (e.status === 403) $("#reenviar-publico").hidden = false;
    $("#senha").setAttribute("aria-invalid", "true");
  } finally {
    $("#enviar").disabled = false;
    $("#enviar").textContent = modo === "login" ? "Entrar" : "Criar conta";
  }
});

$("#reenviar-publico").addEventListener("click", async () => {
  const dados = await postJson("/api/auth/reenviar-confirmacao",
    { email: $("#email").value }).catch(() => null);
  aviso(dados ? dados.detail
    : "Não deu para pedir agora. Tenta de novo em instantes.");
});

$("#form-2fa-login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("#erro-2fa-login").textContent = "";
  try {
    await postJson("/api/auth/login/2fa",
      { desafio: desafio2fa, codigo: $("#codigo-login").value });
    location.href = "/time.html";
  } catch (e) {
    $("#erro-2fa-login").textContent = e.message;
  }
});

$("#form-excluir").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  if (!confirm("Excluir a conta e todos os times salvos? Não tem volta.")) return;
  try {
    await api("/api/auth/conta", { method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ senha: $("#senha-excluir").value }) });
    location.href = "/";
  } catch (e) {
    $("#erro-excluir").textContent = e.message;
  }
});

$("#form-trocar-senha").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("#erro-trocar").textContent = "";
  $("#ok-trocar").textContent = "";
  try {
    await postJson("/api/auth/trocar-senha",
      { senha_atual: $("#senha-atual").value, nova_senha: $("#nova-senha").value });
    $("#senha-atual").value = "";
    $("#nova-senha").value = "";
    $("#ok-trocar").textContent = "Senha trocada. As outras sessões foram encerradas.";
    listarSessoes();
  } catch (e) {
    $("#erro-trocar").textContent = e.message;
  }
});

$("#form-2fa-iniciar").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("#erro-2fa").textContent = "";
  try {
    const dados = await postJson("/api/auth/2fa/iniciar",
      { senha: $("#senha-2fa").value });
    $("#segredo-2fa").textContent = dados.segredo;
    $("#2fa-segredo").hidden = false;
    $("#codigo-2fa").focus();
  } catch (e) {
    $("#erro-2fa").textContent = e.message;
  }
});

$("#form-2fa-confirmar").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("#erro-2fa").textContent = "";
  try {
    const dados = await postJson("/api/auth/2fa/confirmar",
      { codigo: $("#codigo-2fa").value });
    $("#2fa-segredo").hidden = true;
    $("#lista-codigos").textContent = dados.codigos_recuperacao.join("  ");
    $("#2fa-codigos").hidden = false;
    carregarConta();
  } catch (e) {
    $("#erro-2fa").textContent = e.message;
  }
});

$("#form-2fa-desativar").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  if (!confirm("Desativar a verificação em duas etapas?")) return;
  try {
    await postJson("/api/auth/2fa/desativar",
      { senha: $("#senha-2fa-desativar").value,
        codigo: $("#codigo-2fa-desativar").value });
    carregarConta();
  } catch (e) {
    $("#erro-2fa-desativar").textContent = e.message;
  }
});

async function listarSessoes() {
  try {
    const dados = await api("/api/auth/sessoes");
    $("#lista-sessoes").innerHTML = dados.sessoes.map((s) => `
      <p class="sub">${s.atual ? "<strong>Este aparelho</strong> · " : ""}
      ${esc(s.user_agent || "Aparelho desconhecido")}<br>
      Entrou em ${esc(new Date(s.criado_em * 1000).toLocaleString("pt-BR"))} ·
      último uso ${esc(new Date(s.ultimo_uso_em * 1000).toLocaleString("pt-BR"))}
      ${s.atual ? "" : `<button type="button" data-revogar="${esc(s.id)}">Encerrar</button>`}
      </p>`).join("") || '<p class="sub">Nenhuma sessão ativa.</p>';
    document.querySelectorAll("[data-revogar]").forEach((b) =>
      b.addEventListener("click", async () => {
        await api(`/api/auth/sessoes/${b.dataset.revogar}`, { method: "DELETE" })
          .catch(() => {});
        listarSessoes();
      }));
  } catch {
    $("#lista-sessoes").innerHTML = '<p class="sub">Não consegui listar as sessões.</p>';
  }
}

$("#sair-de-tudo").addEventListener("click", async () => {
  if (!confirm("Sair de todos os aparelhos, incluindo este?")) return;
  await postJson("/api/auth/sair-de-tudo", {}).catch(() => {});
  location.reload();
});

$("#exportar").addEventListener("click", async () => {
  const dados = await api("/api/auth/exportar");
  const url = URL.createObjectURL(new Blob(
    [JSON.stringify(dados, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = "pokegg-meus-dados.json";
  a.click();
  URL.revokeObjectURL(url);
});

$("#reenviar-confirmacao").addEventListener("click", async () => {
  const dados = await postJson("/api/auth/reenviar-confirmacao", {})
    .catch(() => null);
  aviso(dados ? dados.detail
    : "Não deu para pedir agora. Tenta de novo em instantes.");
});

async function carregarConta() {
  try {
    const eu = await api("/api/auth/eu");
    $("#meu-email").textContent = eu.email;
    $("#minha-conta").hidden = false;
    $("#status-email").textContent = eu.email_confirmado
      ? "E-mail confirmado."
      : eu.confirmacao_email_ativa
        ? "E-mail ainda não confirmado — confere sua caixa de entrada."
        : "E-mail ainda não confirmado: a confirmação por e-mail ainda "
          + "não está ativa no PokeGG, então confira se digitou certo — "
          + "sem ela, esquecer a senha pode significar perder a conta.";
    $("#reenviar-confirmacao").hidden =
      eu.email_confirmado || !eu.confirmacao_email_ativa;
    $("#status-2fa").textContent = eu.dois_fatores_ativo
      ? "2FA ativo: o login pede o código do app autenticador."
      : "2FA desligado. Ativar protege a conta mesmo se a senha vazar.";
    $("#form-2fa-iniciar").hidden = eu.dois_fatores_ativo;
    $("#form-2fa-desativar").hidden = !eu.dois_fatores_ativo;
    listarSessoes();
  } catch { /* deslogado: só o formulário */ }
}

// Link de confirmação chega com o token no fragmento (#confirmar=...),
// que não vai ao servidor em log; lê, confirma e limpa a URL.
async function confirmarEmailDoLink() {
  const achado = location.hash.match(/^#confirmar=([^&]+)/);
  if (!achado) return;
  history.replaceState(null, "", location.pathname);
  try {
    const dados = await postJson("/api/auth/confirmar-email",
      { token: decodeURIComponent(achado[1]) });
    // Conta criada antes da confirmação por e-mail: a senha antiga
    // foi desativada e chega um link p/ criar a nova (detail explica).
    aviso(dados.detail || "E-mail confirmado. Obrigado!");
  } catch (e) {
    aviso(`Não deu para confirmar: ${e.message}`);
  }
}
confirmarEmailDoLink().then(carregarConta);
