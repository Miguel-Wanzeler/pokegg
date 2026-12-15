"use strict";
let opcoes = [];
let logado = false;
const porNome = () => new Map(opcoes.map((p) => [p.nome, p]));

function montarSlots(valores) {
  const padrao = valores || ["rillaboom", "heatran", "incineroar", "", "", ""];
  $("#slots").innerHTML = padrao.map((valor, i) => `
    <div class="card slot" data-card-slot="${i}">
      <div class="palco" data-palco="${i}"></div>
      <span class="nome nome-slot" data-nome-slot="${i}"></span>
      <span data-tipos-slot="${i}"></span>
      <label class="rotulo" for="slot-${i}">Slot ${i + 1}</label>
      <select id="slot-${i}" data-slot="${i}"><option value="">— vazio —</option>
      ${opcoes.map((p) => `<option value="${esc(p.nome)}" ${p.nome === valor ? "selected" : ""}>${esc(nomeBonito(p.nome))}</option>`).join("")}
      </select></div>`).join("");
  document.querySelectorAll("[data-slot]").forEach((s) => {
    atualizarSlot(Number(s.dataset.slot));
    s.addEventListener("change", () => { atualizarSlot(Number(s.dataset.slot)); analisar(); });
  });
}
// Sprite animado estilo batalha no slot; vazio mostra placeholder tracejado.
function atualizarSlot(i) {
  const valor = document.querySelector(`[data-slot="${i}"]`).value;
  const poke = porNome().get(valor);
  document.querySelector(`[data-card-slot="${i}"]`).classList.toggle("vazio", !poke);
  document.querySelector(`[data-palco="${i}"]`).innerHTML = poke
    ? spriteImg(poke, { animado: true })
    : `<img class="sprite" src="/img/sem-sprite.svg" alt="" width="96" height="96">`;
  document.querySelector(`[data-nome-slot="${i}"]`).textContent =
    poke ? nomeBonito(poke.nome) : "Slot vazio";
  document.querySelector(`[data-tipos-slot="${i}"]`).innerHTML =
    poke ? tiposHtml(poke.tipos_pt) : "";
}
function nomesAtuais() {
  return [...document.querySelectorAll("[data-slot]")].map((s) => s.value).filter(Boolean);
}
async function analisar() {
  const nomes = nomesAtuais();
  if (!nomes.length) {
    $("#analise").innerHTML = vazioHtml("Time vazio.",
      "Escolhe pelo menos 1 Pokémon nos slots acima para ver a análise.");
    return;
  }
  $("#analise").setAttribute("aria-busy", "true");
  try {
    const dados = await api("/api/time", { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ nomes }) });
    const a = dados.analise;
    const repetidos = [...new Set(nomes.filter((n, i) => nomes.indexOf(n) !== i))];
    const buracos = Object.values(a.buracos).sort((x, y) => y.quantos - x.quantos)
      .map((b) => `<tr><td>${esc(b.tipo_pt)}</td><td class="${b.quantos >= 3 ? "fraco" : ""}">${b.quantos} fraco(s)</td>
        <td class="sub">${b.quem.map(nomeBonito).map(esc).join(", ")}</td></tr>`).join("");
    $("#analise").innerHTML = `
      ${repetidos.length ? `<div class="alerta">⚠️ ${repetidos.map(nomeBonito).map(esc).join(", ")} repetido no time — para salvar, cada slot precisa ser um Pokémon diferente.</div>` : ""}
      ${a.alertas.length ? a.alertas.map((t) => `<div class="alerta">⚠️ ${esc(t)} — buraco de tipo.</div>`).join("")
                         : `<div class="ok">Nenhum buraco grave: nenhum tipo pega 3+ do time.</div>`}
      <h2>Buracos de tipo</h2><div class="card tabela-wrap"><table>
        <caption class="sr-only">Quantos do time são fracos a cada tipo</caption>
        ${buracos || "<tr><td>Sem fraquezas.</td></tr>"}</table></div>
      <h2>Cobertura ofensiva (STAB)</h2>
      <div class="card">${a.sem_cobertura_ofensiva.length
        ? `Sem STAB super efetivo contra: <strong>${a.sem_cobertura_ofensiva.map(esc).join(", ")}</strong>.`
        : "STAB do time bate super efetivo em todos os 18 tipos."}</div>`;
  } catch (e) {
    $("#analise").innerHTML = erroHtml(e.message, "analise-retry");
    $("#analise-retry").addEventListener("click", analisar);
  } finally {
    $("#analise").removeAttribute("aria-busy");
  }
}
async function listarSalvos() {
  if (!logado) {
    $("#times-salvos").innerHTML =
      `<p class="sub"><a href="/login.html">Entra ou cria conta</a> para salvar times e abrir de qualquer aparelho.</p>`;
    return;
  }
  try {
    const dados = await api("/api/times");
    const mapa = porNome();
    $("#times-salvos").innerHTML = dados.times.length ? dados.times.map((t) => `
      <div class="card time-salvo">
        <span><strong>${esc(t.nome)}</strong><br>
        <span class="minis">${t.nomes.map((n) => mapa.get(n)
          ? spriteImg(mapa.get(n), { tamanho: 44, classe: "mini" }) : "").join("")}</span><br>
        <span class="sub">${t.nomes.map(nomeBonito).map(esc).join(", ")}</span></span>
        <span><button type="button" data-abrir="${t.id}">Abrir</button>
        <button type="button" class="perigo" data-excluir="${t.id}">Excluir</button></span>
      </div>`).join("")
      : vazioHtml("Nenhum time salvo ainda.", "Monta um time acima, dá um nome e salva.");
    document.querySelectorAll("[data-abrir]").forEach((b) =>
      b.addEventListener("click", () => abrirTime(Number(b.dataset.abrir))));
    document.querySelectorAll("[data-excluir]").forEach((b) =>
      b.addEventListener("click", () => excluirTime(Number(b.dataset.excluir))));
  } catch (e) {
    $("#times-salvos").innerHTML = erroHtml(e.message, "salvos-retry");
    $("#salvos-retry").addEventListener("click", listarSalvos);
  }
}
async function abrirTime(id) {
  try {
    const t = await api(`/api/times/${id}`);
    montarSlots([...t.nomes, "", "", "", "", "", ""].slice(0, 6));
    $("#nome-time").value = t.nome;
    await analisar();
    window.scrollTo({ top: 0, behavior: SEM_ANIMACAO ? "auto" : "smooth" });
  } catch (e) {
    $("#salvar-erro").textContent = e.message;
  }
}
async function excluirTime(id) {
  if (!confirm("Excluir esse time salvo?")) return;
  try {
    await api(`/api/times/${id}`, { method: "DELETE" });
    await listarSalvos();
  } catch (e) {
    $("#salvar-erro").textContent = e.message;
  }
}
async function salvar() {
  $("#salvar-erro").textContent = "";
  $("#salvar-ok").textContent = "";
  const nomes = nomesAtuais();
  if (!nomes.length) { $("#salvar-erro").textContent = "Escolhe pelo menos 1 Pokémon antes de salvar."; return; }
  if (!$("#nome-time").value.trim()) { $("#salvar-erro").textContent = "Dá um nome pro time antes de salvar."; $("#nome-time").focus(); return; }
  const botao = $("#salvar");
  botao.disabled = true;
  botao.textContent = "Salvando…";
  try {
    await api("/api/times", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ nome: $("#nome-time").value, nomes }) });
    $("#nome-time").value = "";
    $("#salvar-ok").textContent = "Time salvo! Ele aparece em “Meus times salvos” aqui embaixo.";
    await listarSalvos();
  } catch (e) {
    $("#salvar-erro").textContent = e.message;
  } finally {
    botao.disabled = false;
    botao.textContent = "Salvar time";
  }
}
async function iniciar() {
  $("#slots").innerHTML = carregandoHtml("Carregando o montador…", 6);
  try {
    opcoes = (await api("/api/pokemon")).pokemon;
  } catch (e) {
    $("#slots").innerHTML = erroHtml(e.message, "time-retry");
    $("#time-retry").addEventListener("click", iniciar);
    $("#analise").innerHTML = "";
    return;
  }
  montarSlots();
  analisar();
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
  listarSalvos();
}
iniciar();
