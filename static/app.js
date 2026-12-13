"use strict";
const view = document.querySelector("#view");
const tabs = document.querySelector("#tabs");
const account = document.querySelector("#account");
const message = document.querySelector("#message");
const pages = { mine: "Mi lista", hall: "Hall of Fame", people: "Perfiles", memories: "Hazañas memorables", perolas: "Top Perolas", potorro: "Top Potorro", buldak: "Buldak" };
let state, page = "mine", person = null, first = "", candidates = [];
const esc = value => String(value).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const full = p => esc([p.first_name,p.surname].filter(Boolean).join(" "));
const salsaColor = score => `hsl(${Math.round(35 - score * 1.75)} 72% 38%)`;

async function api(data) {
  const response = await fetch("/api", {method:"POST", headers:{"Content-Type":"application/json","X-Salsexys":"1"},body:JSON.stringify(data)});
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "No se pudo completar la solicitud.");
  return result;
}
function inputName(id, label) {
  return `<label for="${id}">${label}</label><input id="${id}" name="${id}" maxlength="80" required>`;
}
function socialField() {
  return `<label for="social-url">Enlace de Instagram o TikTok de esta persona (opcional)</label>
  <input id="social-url" type="url" maxlength="500" placeholder="https://www.instagram.com/usuario">`;
}
function socialLink(item) {
  return item.social_url ? `<a href="${esc(item.social_url)}" target="_blank" rel="noopener noreferrer">Ver perfil</a>` : "";
}
function login() {
  tabs.innerHTML = "";
  view.innerHTML = `<section><h1>Pon tu nombre pa</h1><form id="lookup">${inputName("first","Tu nombre")}<button>Continuar</button></form></section>`;
}
function choose(matches) {
  candidates = matches;
  view.innerHTML = `<section><h1>¿Eres esta persona?</h1>${matches.map(p => `<p><button data-login="${p.id}">Sí, soy ${full(p)}</button></p>`).join("")}
  <button data-new>No, crear mi perfil</button></section>`;
}
function passwordChangeForm(force) {
  return `<form id="password-change">
  ${force ? "" : `<label for="current-password">Contraseña actual</label><input id="current-password" type="password" autocomplete="current-password" required>`}
  <label for="new-password">Nueva contraseña</label><input id="new-password" type="password" minlength="8" maxlength="128" autocomplete="new-password" required>
  <label for="confirm-password">Confirma la nueva contraseña</label><input id="confirm-password" type="password" minlength="8" maxlength="128" autocomplete="new-password" required>
  <small>Usa entre 8 y 128 caracteres.</small>
  <button>Guardar contraseña</button></form>`;
}
function profileMenu(me) {
  return `<details class="profile-menu"><summary><span>${full(me)}</span><span class="profile-menu-label">Editar perfil</span></summary>
  <div class="profile-menu-content"><form id="profile-edit">
  <label for="profile-first">Nombre</label><input id="profile-first" name="first" maxlength="80" required value="${esc(me.first_name)}">
  <label for="profile-surname">Apellido</label><input id="profile-surname" name="surname" maxlength="80" value="${esc(me.surname)}">
  <small>Tu nombre será visible para el grupo.</small>
  <button>Guardar perfil</button><span id="profile-status" class="inline-status" role="status" aria-live="polite"></span></form>
  <details class="profile-password"><summary>Cambiar contraseña</summary>${passwordChangeForm(false)}</details>
  <button type="button" class="subtle" data-logout>Salir</button></div></details>`;
}
function entryReviews(item, sourceProfileId) {
  const reviews = state.entry_reviews.filter(review => review.entry_id === item.entry_id);
  const mine = reviews.find(review => review.reviewer_id === state.uid);
  const comments = state.entry_comments.filter(comment => comment.entry_id === item.entry_id);
  const myComment = comments.find(comment => comment.reviewer_id === state.uid);
  const reviewList = reviews.map(review => {
    const sauce = state.scores.find(([score]) => score === review.score);
    const reviewer = esc([review.reviewer_first_name,review.reviewer_surname].filter(Boolean).join(" "));
    return `<li><strong>${reviewer}</strong><span class="review-score" style="--salsa-color:${salsaColor(review.score)}">${review.score} · ${esc(sauce[1])}</span></li>`;
  }).join("");
  const commentList = comments.map(comment => {
    const reviewer = esc([comment.reviewer_first_name,comment.reviewer_surname].filter(Boolean).join(" "));
    return `<li><strong>${reviewer}</strong><p>${esc(comment.comment)}</p></li>`;
  }).join("");
  return `<details class="entry-review" data-entry-review-id="${item.entry_id}">
    <summary>Calificar o comentar a ${esc(item.display_name)} · ${reviews.length} calificaciones · ${comments.length} comentarios</summary>
    <div class="entry-review-content">
      <details class="entry-review-option entry-rating-section">
        <summary>Calificar con una salsa (${reviews.length})</summary>
        <form data-entry-review data-entry="${item.entry_id}" data-source-profile="${sourceProfileId}">
          <label>Tu calificación con una salsa</label>
          <select name="score" required><option value="">Elige una salsa</option>${state.scores.map(([score,label]) =>
            `<option value="${score}" ${mine && mine.score === score ? "selected" : ""}>${score} · ${esc(label)}</option>`).join("")}</select>
          <small>Puedes cambiar tu calificación. Los votos individuales son visibles para todos.</small>
          <button>${mine ? "Actualizar calificación" : "Calificar"}</button>
          <span class="entry-review-status save-status" role="status" aria-live="polite"></span>
        </form>
        ${reviewList ? `<ul class="review-list">${reviewList}</ul>` : "<p>Aún no hay calificaciones.</p>"}
      </details>
      <details class="entry-review-option entry-comment-section">
        <summary>Escribir un comentario (${comments.length})</summary>
        <form data-entry-comment data-entry="${item.entry_id}">
          <label for="entry-comment-${item.entry_id}">Comentario público</label>
          <textarea id="entry-comment-${item.entry_id}" name="comment" rows="3" maxlength="300" required>${myComment ? esc(myComment.comment) : ""}</textarea>
          <small>Hasta 300 caracteres. Puedes editar tu comentario después.</small>
          <button>${myComment ? "Actualizar comentario" : "Publicar comentario"}</button>
          <span class="entry-comment-status save-status" role="status" aria-live="polite"></span>
        </form>
        ${commentList ? `<ul class="entry-comment-list">${commentList}</ul>` : "<p>Aún no hay comentarios.</p>"}
      </details>
    </div>
  </details>`;
}
function table(id, editable) {
  const canChange = id === state.uid;
  const tier = (score, label) => {
    const list = state.ratings.filter(r => r.profile_id === id && r.score === score);
    return `<div class="tier" style="--salsa-color:${salsaColor(score)}"><h3><b>${score}</b> ${esc(label)}</h3>${list.length ? "<ul>"+list.map(r =>
      `${r.has_photo ? `<li><img loading="lazy" alt="Foto de ${esc(r.display_name)}" src="/photo/${id}/${r.entry_id}">` : "<li>"}
      <span>${esc(r.display_name)}</span> ${entryReviews(r,id)} ${socialLink(r)} ${canChange ? `<button type="button" class="subtle" data-edit-rating="${esc(r.display_name)}" data-score="${score}">Cambiar salsa</button>` : ""} ${editable ? `<button type="button" class="subtle" data-remove="${r.entry_id}" data-profile="${id}" aria-label="Quitar a ${esc(r.display_name)}">Quitar</button>` : ""}</li>`).join("")+"</ul>" : "<small>Sin nombres</small>"}</div>`;
  };
  const unclassified = state.ratings.filter(r => r.profile_id === id && r.score == null);
  return (unclassified.length ? `<div class="tier"><h3>Sin clasificar</h3><ul>${unclassified.map(r =>
    `<li><span>${esc(r.display_name)}</span> ${entryReviews(r,id)} ${socialLink(r)} ${editable ? `<button type="button" class="subtle" data-remove="${r.entry_id}" data-profile="${id}" aria-label="Quitar a ${esc(r.display_name)}">Quitar</button>` : ""}</li>`).join("")}</ul></div>` : "") +
    state.scores.map(([score,label]) => tier(score,label)).join("");
}
function personal() {
  return `<h1>Mi lista</h1><h2>Clasificar a una persona</h2><form id="rate">
  ${inputName("name","Nombre de la persona")}${socialField()}<small>El enlace se comparte en las clasificaciones de esta persona.</small>
  <label for="score">Salsa y puntuación</label>
  <select id="score" required><option value="">Elige una salsa</option>${state.scores.map(([v,l]) => `<option value="${v}">${v} · ${esc(l)}</option>`).join("")}</select>
  <label for="photo">Foto opcional</label><input id="photo" type="file" accept="image/jpeg,image/webp,image/png">
  <small>La clasificación se acumula en tu lista. Si repites un nombre, se actualiza.</small>
  <button>Guardar clasificación</button><span id="rate-status" class="save-status" role="status" aria-live="polite"></span></form>${table(state.uid,true)}`;
}
function memories() {
  const photos = state.memories.map(memory => `<figure class="memory-card">
    <img loading="lazy" src="/memory/${memory.id}" alt="${esc(memory.caption || "Hazaña memorable")}">
    <figcaption>${memory.caption ? `<p>${esc(memory.caption)}</p>` : ""}<small>Compartida por ${full(memory)}</small>
    ${memory.profile_id === state.uid || state.is_admin ? `<button type="button" class="subtle" data-memory-delete="${memory.id}">Borrar</button>` : ""}</figcaption>
  </figure>`).join("");
  return `<h1>Hazañas memorables</h1><p>Una galería compartida para todos.</p>
  <form id="memory">
    <label for="memory-photo">Elige una foto</label><input id="memory-photo" type="file" accept="image/jpeg,image/webp,image/png" required>
    <label for="memory-caption">Descripción (opcional)</label><textarea id="memory-caption" maxlength="200" rows="3"></textarea>
    <button>Compartir foto</button>
  </form>
  ${photos ? `<div class="memory-grid">${photos}</div>` : "<p>Todavía no hay hazañas memorables.</p>"}`;
}
function hallOfFame() {
  const top = state.ratings.filter(r => r.profile_id === state.uid && r.score !== null).slice(0, 5);
  return `<h1>Hall of Fame</h1><p>Las cinco personas mejor clasificadas en tu perfil.</p>
  ${top.length ? `<ol>${top.map(r => {
    const sauce = state.scores.find(([score]) => score === r.score);
    return `<li><strong>${esc(r.display_name)}</strong> · ${r.score} puntos · ${esc(sauce[1])} ${socialLink(r)}</li>`;
  }).join("")}</ol>` : "<p>Aún no tienes personas clasificadas para el Hall of Fame.</p>"}`;
}
function numberOptions(selected) {
  return Array.from({length:10},(_,i)=>i+1).map(n=>`<option value="${n}" ${selected===n?"selected":""}>${n}</option>`).join("");
}
function topPage(category, title) {
  const total = state.profiles.length;
  const list = state.tops.filter(t => t.category === category);
  const pending = list.filter(t => t.mine == null).length;
  const items = list.map((t, i) => `<li class="top-item">
    <div class="top-head"><span class="top-rank">${t.mean == null ? "–" : i + 1}</span>
      ${t.has_photo ? `<img class="top-photo" loading="lazy" alt="Foto de ${esc(t.display_name)}" src="/top-photo/${t.id}">` : ""}
      <strong>${esc(t.display_name)}</strong>
      <span class="top-mean">${t.mean == null ? "Sin votos" : t.mean.toLocaleString("es-MX",{maximumFractionDigits:2}) + " / 10"}</span>
      <small>${t.votes} de ${total} votos</small></div>
    <form class="top-vote" data-top-vote="${t.id}">
      <label for="top-score-${t.id}">${t.mine == null ? "Te falta votar" : "Tu voto"}</label>
      <select id="top-score-${t.id}" name="score" required><option value="">Elige</option>${numberOptions(t.mine)}</select>
      <button>${t.mine == null ? "Votar" : "Cambiar voto"}</button>
      ${state.is_admin ? `<button type="button" class="subtle" data-admin-delete-top="${t.id}">Quitar del top</button>` : ""}
    </form>
    ${t.added_by === state.uid || state.is_admin ? `<form class="top-vote" data-top-photo="${t.id}">
      <label for="top-photo-${t.id}">${t.has_photo ? "Cambiar foto" : "Agregar foto"}</label>
      <input id="top-photo-${t.id}" type="file" accept="image/jpeg,image/webp,image/png" required>
      <button class="subtle">Subir foto</button></form>` : ""}</li>`).join("");
  return `<h1>${title}</h1>
  ${pending ? `<p class="top-pending">Te faltan ${pending} por votar.</p>` : ""}
  <details><summary>Agregar a alguien a ${title}</summary>
  <form id="top-add" data-category="${category}">${inputName("name","Nombre de la persona")}
  <label for="top-add-photo">Foto (opcional)</label><input id="top-add-photo" type="file" accept="image/jpeg,image/webp,image/png">
  <label for="top-add-score">Tu número</label><select id="top-add-score" required><option value="">Elige</option>${numberOptions(null)}</select>
  <button>Agregar y votar</button></form></details>
  ${items ? `<ol class="top-list">${items}</ol>` : "<p>Todavía no hay nadie en este top.</p>"}`;
}
function voting() {
  const holder = state.ballots.find(b => b.status === "Aprobada");
  const open = state.ballots.find(b => b.status === "Abierta");
  return `<h1>Buldak</h1><p>Titular actual · <strong>${holder ? esc(holder.display_name) : "Vacante"}</strong></p>
  ${open ? `<h2>Votación por ${esc(open.display_name)}</h2>
  <p>Sí: ${open.yes || 0} · No: ${open.no || 0} · Se necesitan ${Math.floor(open.total/2)+1} votos a favor.</p>
  ${open.mine === -1 ? `<button data-vote="1" data-id="${open.id}">Votar sí</button> <button data-vote="0" data-id="${open.id}">Votar no</button>` : open.mine == null ? "Tu perfil podrá votar en la próxima nominación." : "Tu voto quedó registrado."}
  ${state.is_admin ? `<button type="button" class="subtle" data-admin-delete-ballot="${open.id}">Borrar votación</button>` : ""}` :
  `<form id="nominate">${inputName("name","¿A quién nominas?")}<small>Tu nominación cuenta como un voto a favor. Participan los perfiles registrados al abrir la votación.</small><button>Nominar</button></form>`}
  <button class="subtle" data-refresh>Actualizar votación</button><h2>Historial</h2>
  ${state.ballots.filter(b=>b.status!=="Abierta").map(b=>`<p>${esc(b.display_name)} · ${b.status} · Sí: ${b.yes||0} / No: ${b.no||0} ${state.is_admin ? `<button type="button" class="subtle" data-admin-delete-ballot="${b.id}">Borrar</button>` : ""}</p>`).join("") || "Todavía no hay votaciones cerradas."}`;
}
function render() {
  if (state.login) { account.innerHTML = ""; login(); return; }
  const me = state.profiles.find(p=>p.id===state.uid);
  if (state.must_change_password) {
    tabs.innerHTML = "";
    account.innerHTML = `<details class="profile-menu"><summary><span>${full(me)}</span><span class="profile-menu-label">Cuenta</span></summary><div class="profile-menu-content"><button type="button" class="subtle" data-logout>Salir</button></div></details>`;
    view.innerHTML = `<section><small>Perfil · ${full(me)}</small><h1>Cambia tu contraseña</h1><p>Debes elegir una contraseña personal antes de continuar.</p>${passwordChangeForm(true)}</section>`;
    return;
  }
  account.innerHTML = profileMenu(me);
  tabs.innerHTML = Object.entries(pages).map(([k,l])=>`<button class="tab" data-page="${k}" aria-pressed="${k===page}">${l}</button>`).join("");
  let content;
  if (page==="mine") content=personal();
  if (page==="hall") content=hallOfFame();
  if (page==="memories") content=memories();
  if (page==="people") {
    const member=state.profiles.find(p=>p.id===person) || me;
    const editable = member.id===state.uid || state.is_admin;
    content=`<h1>Perfiles</h1><label for="profile">Ver la lista de</label><select id="profile">${state.profiles.map(p=>`<option value="${p.id}" ${p.id===member.id?"selected":""}>${full(p)}</option>`).join("")}</select><h2>${full(member)}</h2>${table(member.id,editable)}
    ${state.is_admin && member.id!==state.uid ? `<button type="button" class="subtle" data-admin-delete-profile="${member.id}">Borrar perfil y sus datos</button>` : ""}`;
  }
  if (page==="buldak") content=voting();
  if (page==="perolas") content=topPage("perolas","Top Perolas");
  if (page==="potorro") content=topPage("potorro","Top Potorro");
  view.innerHTML=`<section><small>Perfil · ${full(me)}</small>${content}</section>`;
}
async function refresh() { state=await api({op:"state"}); render(); }
async function run(fn) {
  if (document.body.getAttribute("aria-busy")==="true") return;
  document.body.setAttribute("aria-busy","true");
  message.textContent="";
  message.classList.remove("error");
  try { await fn(); } catch(e) {message.textContent=e.message;message.classList.add("error");}
  finally {document.body.removeAttribute("aria-busy");}
}
function fileData(file) {
  if (file.size>6000000) throw Error("La foto debe pesar como máximo 6 MB.");
  return new Promise((resolve,reject)=>{
    const r=new FileReader();
    r.onload=()=>resolve(r.result.split(",")[1]);
    r.onerror=()=>reject(Error("No se pudo leer la foto."));
    r.readAsDataURL(file);
  });
}
document.addEventListener("submit", e=>{
  e.preventDefault();
  const f=e.target;
  run(async()=>{
    if (f.id==="lookup") {
      first=f.elements.first.value;
      const result=await api({op:"lookup",first});
      if(result.matches) {choose(result.matches); return;}
    } else if(f.id==="register") await api({op:"register",first,surname:f.elements.surname.value});
    else if(f.id==="login") await api({op:"login",first,id:Number(f.dataset.profile),password:f.querySelector("#login-password").value});
    else if(f.id==="password-change") {
      const current=f.querySelector("#current-password");
      await api({op:"change_password",current_password:current ? current.value : null,
        new_password:f.querySelector("#new-password").value,
        confirm_password:f.querySelector("#confirm-password").value});
      message.textContent="Contraseña actualizada.";
    }
    else if(f.id==="profile-edit") {
      await api({op:"profile",first:f.elements.first.value,surname:f.elements.surname.value});
      await refresh();
      account.querySelector("#profile-status").textContent="Perfil actualizado.";
      return;
    }
    else if(f.matches("form[data-entry-review]")) {
      const entryId = Number(f.dataset.entry);
      const result = await api({op:"entry_review",entry_id:entryId,
        source_profile_id:Number(f.dataset.sourceProfile),score:Number(f.querySelector('[name="score"]').value)});
      await refresh();
      const details = view.querySelector(`[data-entry-review-id="${entryId}"]`);
      details.open = true;
      details.querySelector(".entry-rating-section").open = true;
      details.querySelector(".entry-review-status").textContent = result.synced_to_list
        ? "Calificación guardada y añadida a tu lista."
        : "Calificación guardada.";
      return;
    }
    else if(f.matches("form[data-entry-comment]")) {
      const entryId = Number(f.dataset.entry);
      await api({op:"entry_comment",entry_id:entryId,comment:f.querySelector('[name="comment"]').value});
      await refresh();
      const details = view.querySelector(`[data-entry-review-id="${entryId}"]`);
      details.open = true;
      details.querySelector(".entry-comment-section").open = true;
      details.querySelector(".entry-comment-status").textContent="Comentario guardado.";
      return;
    }
    else if(f.id==="rate") {
      const file=f.querySelector("#photo").files[0];
      await api({op:"rate",name:f.querySelector("#name").value,score:Number(f.querySelector("#score").value),social_url:f.querySelector("#social-url").value,photo:file ? await fileData(file) : null});
      await refresh();
      view.querySelector("#rate-status").textContent="Clasificación guardada.";
      return;
    } else if(f.id==="memory") {
      const file=f.querySelector("#memory-photo").files[0];
      await api({op:"memory_add",photo:await fileData(file),caption:f.querySelector("#memory-caption").value});
      message.textContent="Hazaña memorable compartida.";
    } else if(f.id==="top-add") {
      const file=f.querySelector("#top-add-photo").files[0];
      await api({op:"top_add",category:f.dataset.category,name:f.querySelector("#name").value,score:Number(f.querySelector("#top-add-score").value),photo:file ? await fileData(file) : null});
      message.textContent="Persona agregada y voto guardado.";
    } else if(f.matches("form[data-top-photo]")) {
      await api({op:"top_photo",id:Number(f.dataset.topPhoto),photo:await fileData(f.querySelector('input[type="file"]').files[0])});
      message.textContent="Foto guardada.";
    } else if(f.matches("form[data-top-vote]")) {
      await api({op:"top_vote",id:Number(f.dataset.topVote),score:Number(f.querySelector('[name="score"]').value)});
      message.textContent="Voto guardado.";
    } else if(f.id==="nominate") await api({op:"nominate",name:f.querySelector("#name").value});
    await refresh();
  });
});
document.addEventListener("click", e=>{
  const b=e.target.closest("button[data-page],button[data-login],button[data-new],button[data-logout],button[data-remove],button[data-vote],button[data-refresh],button[data-edit-rating],button[data-memory-delete],button[data-back-login],button[data-admin-delete-profile],button[data-admin-delete-ballot],button[data-admin-delete-top]");
  if(!b) return;
  run(async()=>{
    const d=b.dataset;
    if("new" in d) {view.innerHTML=`<section><h1>Crear perfil de ${esc(first)}</h1><form id="register">${inputName("surname","Tu apellido")}<button>Crear perfil</button></form></section>`;return;}
    if("backLogin" in d) {choose(candidates);return;}
    if(d.login) {
      const selected=candidates.find(profile=>profile.id===Number(d.login));
      if (!selected) throw Error("Elige un perfil de la lista.");
      view.innerHTML=`<section><h1>Contraseña de ${full(selected)}</h1><form id="login" data-profile="${selected.id}">
      <label for="login-password">Contraseña</label><input id="login-password" type="password" autocomplete="current-password" required>
      <button>Entrar</button></form><button type="button" class="subtle" data-back-login>Volver</button></section>`;
      return;
    }
    if("editRating" in d) {
      const form=view.querySelector("#rate");
      form.querySelector("#name").value=d.editRating;
      form.querySelector("#score").value=d.score;
      form.scrollIntoView({behavior:"smooth",block:"center"});
      form.querySelector("#score").focus();
      return;
    }
    if("memoryDelete" in d) {
      if (!confirm("¿Borrar esta foto de la galería?")) return;
      await api({op:"memory_delete",id:Number(d.memoryDelete)});
    }
    if("adminDeleteProfile" in d) {
      if (!confirm("¿Borrar este perfil y todas sus clasificaciones, fotos y votos?")) return;
      await api({op:"admin_delete_profile",id:Number(d.adminDeleteProfile)});
      person=null;
    }
    if("adminDeleteTop" in d) {
      if (!confirm("¿Quitar a esta persona del top junto con todos sus votos?")) return;
      await api({op:"admin_delete_top",id:Number(d.adminDeleteTop)});
    }
    if("adminDeleteBallot" in d) {
      if (!confirm("¿Borrar esta votación y sus votos?")) return;
      await api({op:"admin_delete_ballot",id:Number(d.adminDeleteBallot)});
    }
    if(d.page) page=d.page;
    if("logout" in d) {await api({op:"logout"}); page="mine";person=null;}
    if(d.remove && confirm("¿Quitar esta Salsita rica  y su foto de tu lista?")) await api({op:"remove",id:Number(d.remove),profile_id:Number(d.profile)});
    if("vote" in d) await api({op:"vote",id:Number(d.id),choice:Number(d.vote)});
    await refresh();
  });
});
view.addEventListener("change", e=>{if(e.target.id==="profile"){person=Number(e.target.value);render();}});
run(refresh);

