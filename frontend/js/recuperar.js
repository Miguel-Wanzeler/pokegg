"use strict";
// Token chega no fragmento (#token=...): não vai ao servidor em log
// nem em Referer. Lê, guarda em memória e limpa a URL na hora.
let tokenRecuperacao = null;
const achado = location.hash.match(/^#token=([^&]+)/);
if (achado) {
  tokenRecuperacao = decodeURIComponent(achado[1]);
  history.replaceState(null, "", location.pathname);
  $("#form-pedir").hidden = true;
  $("#form-redefinir").hidden = false;
}
function postJson(caminho, corpo) {
  return api(caminho, { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(corpo) });
}
$("#form-pedir").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    const dados = await postJson("/api/auth/recuperar-senha",
      { email: $("#email").value });
    $("#aviso-pedir").textContent = dados.detail;
  } catch (e) {
    $("#aviso-pedir").textContent = e.message;
  }
});
$("#form-redefinir").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    await postJson("/api/auth/redefinir-senha",
      { token: tokenRecuperacao, nova_senha: $("#nova-senha").value });
    location.href = "/login.html";
  } catch (e) {
    $("#erro-redefinir").textContent = e.message;
  }
});
