"use strict";
let modo = "login"; // ou "cadastro"
function alternar() {
  modo = modo === "login" ? "cadastro" : "login";
  $("#titulo").textContent = modo === "login" ? "Entrar" : "Criar conta";
  $("#enviar").textContent = modo === "login" ? "Entrar" : "Criar conta";
  $("#alternar").textContent = modo === "login"
    ? "Não tem conta? Criar conta" : "Já tem conta? Entrar";
  $("#senha").autocomplete = modo === "login" ? "current-password" : "new-password";
  $("#erro").textContent = "";
}
$("#alternar").addEventListener("click", (ev) => { ev.preventDefault(); alternar(); });
$("#form-conta").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("#erro").textContent = "";
  $("#enviar").disabled = true;
  try {
    await api(`/api/auth/${modo}`, { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: $("#email").value, senha: $("#senha").value }) });
    location.href = "/time.html";
  } catch (e) {
    $("#erro").textContent = e.message;
  } finally {
    $("#enviar").disabled = false;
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
api("/api/auth/eu").then((eu) => {
  $("#meu-email").textContent = eu.email;
  $("#minha-conta").hidden = false;
}).catch(() => { /* deslogado: só o formulário */ });
