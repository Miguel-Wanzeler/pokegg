"use strict";
let opcoes = [];
let logado = false;
function montarSlots(valores) {
  const padrao = valores || ["rillaboom", "heatran", "incineroar", "", "", ""];
  $("#slots").innerHTML = padrao.map((valor, i) => `
    <div class="card slot"><label class="rotulo">Slot ${i + 1}</label>
    <select data-slot="${i}"><option value="">— vazio —</option>
    ${opcoes.map((p) => `<option value="${esc(p.nome)}" ${p.nome === valor ? "selected" : ""}>${esc(nomeBonito(p.nome))}</option>`).join("")}
    </select></div>`).join("");
  document.querySelectorAll("[data-slot]").forEach((s) => s.addEventListener("change", analisar));
}
function nomesAtuais() {
  return [...document.querySelectorAll("[data-slot]")].map((s) => s.value).filter(Boolean);
}
async function analisar() {
  const nomes = nomesAtuais();
  if (!nomes.length) { $("#analise").innerHTML = `<p class="sub">Escolhe pelo menos 1 Pokémon.</p>`; return; }
  const dados = await api("/api/time", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ nomes }) });
  const a = dados.analise;
  const buracos = Object.values(a.buracos).sort((x, y) => y.quantos - x.quantos)
    .map((b) => `<tr><td>${esc(b.tipo_pt)}</td><td class="${b.quantos >= 3 ? "fraco" : ""}">${b.quantos} fraco(s)</td>
      <td class="sub">${b.quem.map(nomeBonito).map(esc).join(", ")}</td></tr>`).join("");
  $("#analise").innerHTML = `
    ${a.alertas.length ? a.alertas.map((t) => `<div class="alerta">⚠️ ${esc(t)} — buraco de tipo.</div>`).join("")
                       : `<div class="ok">Nenhum buraco grave: nenhum tipo pega 3+ do time.</div>`}
    <h2>Buracos de tipo</h2><div class="card"><table>${buracos || "<tr><td>Sem fraquezas.</td></tr>"}</table></div>
    <h2>Cobertura ofensiva (STAB)</h2>
    <div class="card">${a.sem_cobertura_ofensiva.length
      ? `Sem STAB super efetivo contra: <strong>${a.sem_cobertura_ofensiva.map(esc).join(", ")}</strong>.`
      : "STAB do time bate super efetivo em todos os 18 tipos."}</div>`;
}
async function listarSalvos() {
  if (!logado) {
    $("#times-salvos").innerHTML =
      `<p class="sub"><a href="/login.html">Entra ou cria conta</a> para salvar times e abrir de qualquer aparelho.</p>`;
    return;
  }
  const dados = await api("/api/times");
  $("#times-salvos").innerHTML = dados.times.length ? dados.times.map((t) => `
    <div class="card time-salvo">
      <strong>${esc(t.nome)}</strong>
      <span class="sub">${t.nomes.map(nomeBonito).map(esc).join(", ")}</span>
      <span><button type="button" data-abrir="${t.id}">Abrir</button>
      <button type="button" class="perigo" data-excluir="${t.id}">Excluir</button></span>
    </div>`).join("")
    : `<p class="sub">Nenhum time salvo ainda. Monta um acima e salva.</p>`;
  document.querySelectorAll("[data-abrir]").forEach((b) =>
    b.addEventListener("click", () => abrirTime(Number(b.dataset.abrir))));
  document.querySelectorAll("[data-excluir]").forEach((b) =>
    b.addEventListener("click", () => excluirTime(Number(b.dataset.excluir))));
}
async function abrirTime(id) {
  const t = await api(`/api/times/${id}`);
  const valores = [...t.nomes, "", "", "", "", "", ""].slice(0, 6);
  montarSlots(valores);
  $("#nome-time").value = t.nome;
  await analisar();
  window.scrollTo({ top: 0, behavior: "smooth" });
}
async function excluirTime(id) {
  if (!confirm("Excluir esse time salvo?")) return;
  await api(`/api/times/${id}`, { method: "DELETE" });
  await listarSalvos();
}
async function salvar() {
  $("#salvar-erro").textContent = "";
  try {
    await api("/api/times", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ nome: $("#nome-time").value, nomes: nomesAtuais() }) });
    $("#nome-time").value = "";
    await listarSalvos();
  } catch (e) {
    $("#salvar-erro").textContent = e.message;
  }
}
async function iniciar() {
  opcoes = (await api("/api/pokemon")).pokemon;
  montarSlots();
  await analisar();
  try {
    const eu = await api("/api/auth/eu");
    logado = true;
    $("#salvar-aviso").textContent = `Logado como ${eu.email}. O time fica salvo na sua conta.`;
    $("#salvar-form").hidden = false;
    $("#salvar").addEventListener("click", salvar);
  } catch {
    $("#salvar-aviso").innerHTML =
      `<a href="/login.html">Entra ou cria conta</a> para salvar esse time. Sem conta, o montador funciona igual — só não salva.`;
  }
  await listarSalvos();
}
iniciar().catch(() => { $("#analise").innerHTML = `<p class="sub">Não consegui carregar agora.</p>`; });
