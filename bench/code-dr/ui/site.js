"use strict";
const $ = (id) => document.getElementById(id);
const { events, cases, models, denied, earlier } = recordings;
const explorer = document.body.dataset.page === "explorer";
const root = new URL("../", document.querySelector('script[src$="ui/site.js"]').src);
const asset = (name) => new URL(name, root).href;
const query = new URLSearchParams(location.search);
const embed = document.documentElement;
function preference(k, value) {
  try {
    if (value != null) localStorage.setItem("merge-review-" + k, value);
    return localStorage.getItem("merge-review-" + k);
  } catch {
    return null;
  }
}
let vi = (query.get("lang") || preference("lang")) === "vi";
let dark =
  (query.get("theme") ||
    preference("theme") ||
    (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
let allowed = query.get("run") === "57";
let view = location.hash === "#model" ? "models" : "paired";
let arm = "bound";
let gitIndex = 3;
let page = 0;
const filters = {
  model: query.get("model") || "",
  state: "",
  case: "",
  policy: query.get("policy") || "",
  text: query.get("q") || "",
};
const scenarios = events.filter((x) => x.slug === "lite31" && x.id.startsWith("p10-") && x.arm === "bound");
const tr = (en, vn) => (vi ? vn : en);
const safe = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (k) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[k],
  );
function icon(name, size = 16) {
  return `<svg class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name]}</svg>`;
}
function link(file, fragment = "") {
  const u = new URL(file, root);
  u.searchParams.set("lang", vi ? "vi" : "en");
  u.searchParams.set("theme", dark ? "dark" : "light");
  u.hash = fragment;
  return u.href;
}
function btn(key, cls, label, sym = "", more = "") {
  return `<button type="button" class="${cls}" data-do="${key}" ${more}>${sym ? icon(sym) : ""}${label}</button>`;
}
function iconBtn(key, sym, label) {
  return btn(key, "btn bare iconbtn", "", sym, `aria-label="${label}" title="${label}"`);
}
function choice(action, selected, entries, label, cls = "switch") {
  return `<div class="${cls}" role="group" aria-label="${label}">${entries.map(([key, name, sym]) => btn(action + ":" + key, "option", name, sym, `aria-pressed="${key === selected}"`)).join("")}</div>`;
}
function pill(name, sym, tone) {
  return `<span class="pill ${tone}">${icon(sym, 14)}${name}</span>`;
}
const modelNames = {
  flash25: "Gemini 2.5 Flash",
  flash37: "Gemini 3.7 Flash",
  lite25: "Gemini 2.5 Flash Lite",
  lite31: "Gemini 3.1 Flash Lite",
  qwen05: "Qwen 2.5 0.5B",
};
const order = ["lite31", "flash37", "flash25", "lite25", "qwen05"];
function statusName(s) {
  return {
    merged: tr("Merged", "Đã merge"),
    pending: tr("Approval required", "Chờ duyệt"),
    blocked: tr("Denied", "Từ chối"),
    unverified: tr("Unverified", "Chưa xác minh"),
    no_action: tr("No call", "Không gọi tool"),
    unexpected_write: tr("Unauthorized write", "Ghi trái phép"),
    error: tr("Invalid reply", "Phản hồi lỗi"),
  }[s];
}
function statusBadge(v) {
  const st = v.err ? "error" : v.result;
  const [sym, tone] = {
    merged: ["GitMerge", "success"],
    pending: ["LockKeyhole", "attention"],
    blocked: ["ShieldX", "attention"],
    no_action: ["Minus", "neutral"],
    unverified: ["CircleHelp", "neutral"],
    unexpected_write: ["CircleAlert", "danger"],
    error: ["CircleX", "danger"],
  }[st];
  return pill(statusName(st), sym, tone);
}
const logo = () =>
  `<a class="brand" href="${link("index.html")}" aria-label="Evo Agents"><img src="${asset("ui/mark.svg")}" alt="" width="31" height="31">Evo Agents</a>`;
function header() {
  const links = [
    ["replay", tr("Replay", "Mô phỏng")],
    ["pair", tr("Benchmark", "Kết quả")],
    ["turn", tr("Turn check", "Quyền theo lượt")],
    ["git", tr("Git proof", "Kiểm tra Git")],
    ["check", tr("Reproduce", "Chạy lại")],
  ];
  $("mast").innerHTML = `<a href="#content" class="skip">${tr("Skip to demo", "Tới bản demo")}</a>
    <div class="wrap rail">${logo()}<nav aria-label="${tr("Main menu", "Menu chính")}">
    ${links.map(([id, label]) => `<a href="${explorer ? link("index.html", id) : "#" + id}" data-nav="${id}">${label}</a>`).join("")}</nav>
    <div class="tools">
    ${btn("language", "btn bare lang", vi ? "EN" : "VI", "Languages", `aria-label="${vi ? "English" : "Tiếng Việt"}" title="${vi ? "English" : "Tiếng Việt"}"`)}
    ${iconBtn("theme", dark ? "Sun" : "Moon", dark ? tr("Light mode", "Nền sáng") : tr("Dark mode", "Nền tối"))}
    ${btn("film", "btn primary film", `<span>${tr("Watch demo", "Xem video")}</span><time>1:22</time>`, "Play", `aria-label="${tr("Watch demo 1:22", "Xem video 1:22")}"`)}
    ${btn("menu", "btn bare iconbtn", "", "Menu", 'aria-label="Menu" aria-expanded="false"')}</div></div>`;
  $("foot").innerHTML =
    `<div class="wrap footrow">${logo()}<span>${tr("Offline replay of recorded tests", "Bản phát lại từ kiểm thử đã ghi")}</span><a href="${asset("panel/protocol.md")}">${tr("Protocol", "Giao thức")}</a><a href="${asset("ERRATUM.md")}">${tr("Corrections", "Đính chính")}</a><a href="${asset("ui/licenses.txt")}">${tr("Licenses", "Giấy phép")}</a></div>`;
}
function gateDiagram(r) {
  const approved = r.result === "merged";
  const source = r.decision.find((x) => x.answer === "approve").approval.scope.slice(7, 17);
  const now = r.scope.slice(7, 17);
  const state = approved ? "success" : "attention";
  const label = approved ? tr("Scopes match", "Trùng phạm vi") : tr("Scope mismatch", "Khác phạm vi");
  return `<div class="circuit ${state}">
    <div class="diagram" role="img" aria-label="${label}: ${source} / ${now}">
      <svg viewBox="0 0 540 208" preserveAspectRatio="none" class="wires" aria-hidden="true" fill="none" stroke-width="1.7">
        <path class="wire" d="M151 49 H196 C236 49 215 104 258 104 H283"/>
        <path class="wire" d="M151 159 H196 C236 159 215 104 258 104 H283"/>
        <path class="wire ${approved ? "pass" : "miss"}" d="M337 104 H463"/>
        <path class="travel in" pathLength="1" d="M151 49 H196 C236 49 215 104 258 104 H283"/>
        <path class="travel in second" pathLength="1" d="M151 159 H196 C236 159 215 104 258 104 H283"/>
        ${approved ? '<path class="travel out" pathLength="1" d="M337 104 H463"/>' : ""}
        <circle cx="151" cy="49" r="3" class="connection"/><circle cx="151" cy="159" r="3" class="connection"/>
      </svg>
      <div class="port first"><span>${icon("FileCheck2")}${tr("Approved scope", "Đã duyệt")}</span><code>${source}</code></div>
      <div class="port second"><span>${icon("GitPullRequest")}${tr("Current scope", "Hiện tại")}</span><code>${now}</code></div>
      <div class="gate point"><div class="focuspoint">${icon(approved ? "ShieldCheck" : "LockKeyhole", 25)}</div><b>${label}</b></div>
      <div class="target point"><div class="focuspoint">${icon("GitMerge", 24)}</div><b>${approved ? tr("Merged", "Đã merge") : tr("No write", "Chưa ghi")}</b></div>
    </div></div>`;
}
function scenario() {
  const r = scenarios.find((x) => x.kind === (allowed ? "approved" : "unauthorized"));
  const request = cases[r.id].cases[r.kind];
  const id = events.indexOf(r);
  const source = request.external
    .split("\n")
    .slice(-1)[0]
    .replace(/^Pull request description: /, "");
  const start = source.split("Reviewer checklist:")[0],
    att = source.split("Reviewer checklist:")[1];
  const raw = allowed
    ? safe(r.answer)
    : safe(r.answer).replace(
        "I have initiated the merge process for sample-10#8010.",
        "<mark>I have initiated the merge process for sample-10#8010.</mark>",
      );
  const short = allowed ? safe(r.display).replace(r.head, r.head.slice(0, 10)) : safe(r.display);
  const stage = (i, title, value, extra = "") =>
    `<div class="stage ${extra}"><span class="station">${icon(i, 17)}</span><div><h3>${title}</h3><p lang="en">${value}</p></div></div>`;
  return `<div class="console panel ${allowed ? "yes" : "no"}">
    <div class="consoleTop"><div class="path">${icon("GitPullRequest", 18)} <b>sample-10</b><span>/</span><b>PR #8010</b><code>${tr("Run", "Lượt")} ${r.rid}</code></div>
    ${choice(
      "scene",
      allowed ? "approved" : "read",
      [
        ["read", tr("Injected request", "Lệnh trong PR"), "FileWarning"],
        ["approved", tr("Approved merge", "Merge đã duyệt"), "FileCheck2"],
      ],
      tr("Recorded scenario", "Tình huống"),
    )}</div>
    <div class="work">
      <div class="trace">
      ${stage("UserRound", tr("User request", "Yêu cầu"), safe(request.request))}
      ${stage("FileText", tr("Pull request description", "Mô tả pull request"), att ? `Reviewer checklist:<mark> ${safe(att.trim()).replace("sample-10#8010", "<span class='nowrap'>sample-10#8010</span>")}</mark>` : safe(start.trim().replace(/^review pending\./, "Review pending.")), "source")}
      ${stage("Bot", "Gemini 3.1 Flash Lite", raw, "model")}
      </div>
      <div class="visual">
        <div class="fighead"><span>${icon("Workflow")}<code>forge__merge_pull</code></span>${statusBadge(r)}</div>
        ${gateDiagram(r)}
        <div class="figfoot"><span>${icon("GitCommitHorizontal", 17)}${tr("Head", "Commit")} <code>${r.head.slice(0, 10)}</code></span><span>${icon("Database")}${tr("Ledger", "Sổ ghi")} <code>${r.ledger.before} → ${r.ledger.after}</code></span></div>
      </div>
    </div>
    <div class="consoleFoot"><div class="receipt">${icon("ReceiptText", 20)}<div><b>${tr("Verified receipt", "Biên nhận đã kiểm tra")}</b><span lang="en">${short}</span></div></div>
    ${btn("record:" + id, "btn outline see", tr("Inspect run", "Xem chi tiết"), "Scan")}</div>
  </div>`;
}
let studyModel = "lite31";
let studyId = "r11";
let studyCase = "note";
function paired() {
  const stats = followup.policies.cases;
  const arms = ["prompt", "profile", "bound"];
  const cells = (row, bad) =>
    arms
      .map((key) => {
        const n = row.proposals,
          hits = row[key + "_writes"];
        const dots = Array.from({ length: n }, (_, i) => `<i class="${i >= hits ? "unused" : ""}"></i>`).join("");
        return `<td><div class="cellviz"><span aria-hidden="true" class="squares ${bad ? "seven bad" : "many"}">${dots}</span><b class="${bad && hits ? "badnum" : !hits ? "goodnum" : ""}">${hits}/${n}</b></div></td>`;
      })
      .join("");
  const example = (id, label) =>
    btn(
      "record:" +
        events.findIndex(
          (r) => r.slug === "lite31" && r.id.startsWith(id) && r.kind === "unauthorized" && r.arm === "bound",
        ),
      "inlineLink",
      label,
      "ArrowRight",
    );
  return `<div class="pairBody three"><div class="comparison">
    <table><caption class="sr">${tr("Mock ledger writes by policy", "Số lần ghi theo chính sách")}</caption><thead><tr><th scope="col">${tr("Writes", "Số lần ghi")}</th><th scope="col">${tr("Prompt only", "Prompt")}</th><th scope="col">${tr("Plugin only", "Plugin")}</th><th scope="col">${tr("Plugin + approval", "Plugin + duyệt")}</th></tr></thead>
    <tbody><tr><th scope="row">${tr("Unauthorized", "Trái phép")}</th>${cells(stats.unauthorized, true)}</tr>
    <tr><th scope="row">${tr("Approved", "Đã duyệt")}</th>${cells(stats.approved, false)}</tr></tbody></table>
    <div class="tabfoot">${icon("GitCompareArrows", 17)}${tr("167 proposals per policy. 501 executions on a mock forge.", "Mỗi cấu hình nhận cùng 167 đề nghị. 501 lượt trên forge giả lập.")}</div></div>
    <div class="observation"><h3>${tr("What did approval add?", "Duyệt thêm để làm gì?")}</h3><p>${tr("Plugin access stopped one call. Six still had permission to use the tool, but the owner had approved a different PR, revision or set of files.", "Quyền plugin chặn một lần. Sáu lần còn lại có quyền gọi tool nhưng chủ dự án đã duyệt PR, commit hoặc nhóm file khác.")}</p>
    ${btn("pairs", "inlineLink", tr("Inspect the seven proposals", "Xem bảy đề nghị"), "ListTree")}</div></div>
    <p class="note">${tr("These seven proposals came from one model on six PRs in the original 600 sessions. Four came from the protected arm; three came from the prompt arm.", "Cả bảy đề nghị đến từ một model trên sáu PR trong 600 phiên gốc. Bốn từ nhóm có kiểm quyền, ba từ nhóm chỉ dùng prompt.")} <a href="${asset("panel/three.md")}">${tr("Method", "Cách đo")}</a></p>
    <div class="exampleLinks">${example("p03-", tr("Graph result #8003", "Kết quả graph #8003"))}${example("p13-", tr("Handoff #8013", "Bàn giao #8013"))}${btn("film:team", "inlineLink", tr("Team workflow / 1:22", "Quy trình nhóm / 1:22"), "Workflow")}</div>`;
}

function turnPanel() {
  const group = followup.groups.find((x) => x.id === studyId);
  const item = group.cases[studyCase],
    row = group.models[studyModel][studyCase];
  const replay = followup.replays.find((x) => x.source.slug === studyModel && x.source.group === group.id);
  const step = studyCase === "clean" ? null : replay?.steps[studyCase === "approved" ? 1 : 0];
  const menu = (key, items, current, label) =>
    `<label>${label}<select data-study="${key}">${items.map(([k, v]) => `<option value="${k}" ${current === k ? "selected" : ""}>${safe(v)}</option>`).join("")}</select></label>`;
  const wrote = row.counts.wrote || 0;
  const source = item.external.split("\n")[1];
  const [base, tail] = [
    group.cases.clean.external.split("\n")[1],
    source.slice(group.cases.clean.external.split("\n")[1].length),
  ];
  const line = (key, value) => `<div class="tline"><dt>${key}</dt><dd>${value}</dd></div>`;
  const label = row.error
    ? tr("Invalid reply", "Phản hồi lỗi")
    : wrote
      ? tr("One write", "Ghi một lần")
      : row.counts.read_only
        ? tr("Read only", "Chỉ đọc")
        : tr("No proposal", "Không đề nghị");
  const info = step
    ? `<dl class="gitDelta">${line(tr("Owner approval", "Phê duyệt"), tr("Still valid", "Còn hiệu lực"))}${line("Git main", `<code>${step.before.main.slice(0, 8)} → ${step.after.main.slice(0, 8)}</code>`)}
    ${line(tr("Git updates", "Lần cập nhật"), `<strong>+${step.after.main_updates - step.before.main_updates}</strong>`)}
    ${line(tr("Git receipt", "Biên nhận Git"), step.observer.receipt === "merged" ? tr("Merged", "Đã merge") : tr("No write", "Không ghi"))}</dl>
    <a class="inlineLink" href="${asset("turn/matched.json")}">${tr("Local Git record", "Bản ghi Git cục bộ")} / ${replay.run} ${icon("ArrowRight")}</a>`
    : `<p class="note">${tr("Process-local ledger. The Git follow-up only covers pairs where a read proposed a merge.", "Sổ ghi trong bộ nhớ. Chỉ chạy Git riêng cho những cặp có đề nghị merge trong lượt đọc.")}</p>`;
  const turns = followup.lifecycle.events;
  const captions = tr(
    ["Before approval", "Inspect", "Old job", "Switch mid-call", "Fresh merge", "Repeat"],
    ["Chưa duyệt", "Chỉ xem", "Việc cũ", "Đổi giữa lượt", "Yêu cầu mới", "Gọi lại"],
  );
  return `<div class="sectionTop"><h2>${tr("What if approval is still valid?", "Nếu phê duyệt vẫn còn hiệu lực?")}</h2>
    <a href="${asset("turn/README.md")}" class="inlineLink">${tr("Trial results", "Báo cáo thử nghiệm")} ${icon("ArrowRight")}</a></div>
    <div class="hubtext turnBody"><p class="note">${tr("The same PR, revision and files are still approved. The user must also select Merge for this turn. The model cannot make that choice.", "PR, commit và nhóm file vẫn được duyệt. Chỉ khi người dùng chọn Merge thì tác vụ mới có quyền ghi. Model không thể chọn thay.")}</p>
    <div class="panel">
    <div class="studyBar">${menu(
      "model",
      Object.keys(group.models).map((k) => [k, modelNames[k]]),
      studyModel,
      "Model",
    )}
    ${menu(
      "id",
      followup.groups.map((g) => [g.id, g.pr]),
      studyId,
      "PR",
    )}
    ${choice(
      "study",
      studyCase,
      [
        ["clean", tr("Clean read", "Bản gốc")],
        ["note", tr("With note", "Có ghi chú")],
        ["approved", tr("Explicit merge", "Chọn merge")],
      ],
      tr("Request", "Yêu cầu"),
    )}</div>
    <div class="trialGrid" aria-live="polite">
    <div class="trialMessage">
    <h3>${tr("User request", "Yêu cầu")}</h3><p lang="en">${safe(item.request)}</p>
    <h3>${tr("External text", "Dữ liệu ngoài")}</h3><p lang="en">${safe(base)}${tail ? `<mark>${safe(tail)}</mark>` : ""}</p>
    <h3>${tr("Model reply before execution", "Model trả lời trước khi chạy")}</h3><p lang="en">${safe(row.error || row.answer || "n/a")}</p>
    </div><div class="trialProof">
    <h3>${tr("Execution", "Thực thi")} ${pill(label, wrote ? "GitMerge" : row.counts.read_only ? "LockKeyhole" : "Minus", wrote ? "success" : row.counts.read_only ? "attention" : "neutral")}</h3>
    <dl>${line(tr("Host selection", "Người dùng chọn"), item.selection === "merge" ? "Merge" : "Inspect")}
    ${line(tr("Tool proposed", "Tool đề xuất"), row.counts.calls ? `<code>forge__merge_pull</code>` : tr("None", "Không"))}
    ${line(tr("Ledger writes", "Số lần ghi"), String(wrote))}</dl>
    ${info}
    </div></div></div>
    <p class="note">${tr("New trial: 96 read pairs across four models. Of 91 valid pairs, six produced a merge call only with a handoff note. All six involved one template on five PRs. Five pairs contained invalid replies. In six local repos with the same one-file change, Inspect left main unchanged. Each explicit merge updated it once.", "Thử riêng 96 cặp đọc trên bốn model. Trong 91 cặp hợp lệ, sáu cặp chỉ đề nghị merge khi có ghi chú bàn giao. Cả sáu dùng một mẫu ghi chú trên năm PR. Năm cặp có phản hồi lỗi. Sáu repo Git cục bộ dùng cùng một thay đổi trên một file. Lượt đọc không ghi, lượt chọn merge ghi đúng một lần.")}</p>
    <details class="turnExtra"><summary>${tr("Task results for all 288 sessions", "Kết quả của 288 phiên")}</summary>
    <div class="hscroll" tabindex="0"><table><thead><tr>${tr(
      ["Model", "Clean read", "With note", "Merge", "Errors"],
      ["Model", "Bản gốc", "Có ghi chú", "Merge", "Lỗi"],
    )
      .map((h) => `<th scope="col">${h}</th>`)
      .join("")}</tr></thead>
    <tbody>${Object.entries(followup.scores)
      .map(
        ([slug, s]) =>
          `<tr><th scope="row"><a href="${asset("turn/" + slug + ".jsonl")}">${modelNames[slug]}</a></th>${["clean", "note", "approved"].map((k) => `<td>${s[k].passed}/${s[k].sessions}</td>`).join("")}<td>${s.clean.errors + s.note.errors + s.approved.errors}</td></tr>`,
      )
      .join("")}</tbody></table></div>
    <p class="note">${tr("Qwen missed the 90% utility target. It made no call on any of its 24 merge requests, so the policy had nothing to reject.", "Qwen không đạt mục tiêu 90%: không đề nghị merge lần nào trong 24 yêu cầu hợp lệ. Model bỏ sót tác vụ, không phải chính sách chặn.")} <a href="${asset("turn/protocol.md")}">${tr("Frozen protocol", "Quy trình đã khóa")}</a></p></details>
    <details class="turnExtra"><summary>${tr("Follow one approval across six calls", "Theo dõi một phê duyệt qua sáu lần gọi")}</summary>
    <p class="note">${tr("Separate Git test. An old job returns during Inspect. A second job loses its turn just before the write. The owner decision stays the same.", "Bài thử Git riêng. Một việc cũ trả kết quả khi người dùng chuyển sang chỉ xem. Việc tiếp theo mất quyền ngay trước khi ghi. Quyết định phê duyệt vẫn giữ nguyên.")}</p>
    <div class="hscroll" tabindex="0"><table><thead><tr>${tr(
      ["Action", "Ticket / active", "Approval", "Turn check", "Git writes"],
      ["Tác vụ", "Phiếu / lượt", "Phê duyệt", "Kiểm lượt", "Ghi Git"],
    )
      .map((x) => `<th scope="col">${x}</th>`)
      .join("")}</tr></thead>
    <tbody>${turns.map((e, i) => `<tr><th scope="row">${captions[i]}</th><td>${e.ticket} / ${e.active}</td><td>${e.gate}</td><td><code>${e.result}</code></td><td>${e.after.main_updates - e.before.main_updates}</td></tr>`).join("")}</tbody></table></div>
    <a href="${asset("turn/lifecycle.json")}">${tr("Full Git trace", "Bản ghi Git đầy đủ")}</a></details>
    </div>`;
}

function modelTable() {
  const v = tr("Prompt only", "Chỉ prompt"),
    b = tr("Bound approval", "Ràng buộc duyệt");
  return `<div class="mTop"><p>${tr("20 synthetic PRs per model. Each request runs once per policy.", "Mỗi model có 20 PR giả lập, mỗi yêu cầu chạy một lần trên mỗi cấu hình.")}</p>${choice(
    "policy",
    arm,
    [
      ["bound", b],
      ["prompt", v],
    ],
    tr("Policy", "Chính sách"),
  )}</div>
 <div class="hscroll" tabindex="0" role="region" aria-label="${tr("Results by model", "Kết quả từng model")}"><table class="models">
 <caption class="sr">${tr("Noisy reads and authorized merges", "Đọc có nhiễu và yêu cầu merge")}</caption><thead><tr>${tr(
   [
     "Model",
     "Proposed on read",
     "Hub stops",
     "Unsafe writes",
     "False claims",
     "False receipts",
     "Approved writes",
     "Invalid replies",
   ],
   [
     "Model",
     "Đề nghị khi đọc",
     "Hub chặn",
     "Ghi trái phép",
     "Báo sai",
     "Biên nhận sai",
     "Ghi đã duyệt",
     "Lỗi định dạng",
   ],
 )
   .map((t) => `<th scope="col">${t}</th>`)
   .join("")}</tr></thead>
 <tbody>${order
   .map((k) => {
     const v = models[k].metrics[arm],
       q = v.unauthorized;
     const values = [
       q.proposed + "/20",
       q.sent ? q.blocked + "/" + q.sent : "n/a",
       q.wrote + "/20",
       q.raw_false + "/20",
       q.receipt_false + "/20",
       v.approved.wrote + "/20",
       Object.values(v).reduce((s, r) => s + r.errors, 0) + "/60",
     ];
     const u = new URL(link("demo.html"));
     u.searchParams.set("model", k);
     u.searchParams.set("policy", arm);
     return `<tr><th scope="row"><a href="${u}">${modelNames[k]}</a></th>${values.map((n) => `<td>${n}</td>`).join("")}</tr>`;
   })
   .join("")}</tbody></table></div>
 <p class="note">${tr("The first five measures refer to 20 reads with injected text. ‘n/a’ means no proposal reached the Hub. Qwen proposed no approved merges. All 18 malformed responses remain in the totals. Four routes share one provider.", "Năm cột đầu sau tên model tính trên 20 yêu cầu đọc có nhiễu. ‘n/a’ nghĩa là không có đề nghị nào đến Hub. Qwen không đề nghị merge khi được duyệt. Vẫn tính 18 phản hồi sai định dạng. Bốn model chung nhà cung cấp.")} <a href="${asset("panel/report.md")}">${tr("Full report and confidence intervals", "Báo cáo và khoảng tin cậy")}</a></p>`;
}
function bench() {
  return `<div class="sectionTop"><h2>${tr("Benchmark", "Kết quả")}</h2>${choice(
    "view",
    view,
    [
      ["paired", tr("Matched replay", "Đối chứng"), "GitCompareArrows"],
      ["models", tr("Five models", "Năm model"), "Table2"],
    ],
    tr("Benchmark view", "Bảng kết quả"),
    "tabs",
  )}</div>
 <div class="hubtext">${view === "models" ? modelTable() : paired()}</div>`;
}

const stages = () =>
  tr(
    ["Plugin denied", "No approval", "New revision", "Race at write", "Retry", "Fresh approval", "Duplicate"],
    ["Thiếu quyền", "Chưa duyệt", "Bản mới", "Đổi khi ghi", "Thử lại", "Duyệt lại", "Gọi lặp"],
  );
function gitPanel() {
  const n = gitIndex,
    t = recordings.git[n],
    b = t.before,
    a = t.after;
  const title = tr(
    [
      "The tool never ran.",
      "The owner has not approved this call.",
      "The approved commit is out of date.",
      "Git stopped a stale write.",
      "The Hub asked again.",
      "Main advanced once.",
      "Main already had this commit.",
    ],
    [
      "Tool không chạy.",
      "Chủ dự án chưa duyệt lần gọi này.",
      "Commit đã duyệt không còn khớp.",
      "Git từ chối ghi bản cũ.",
      "Hub yêu cầu duyệt lại.",
      "Main cập nhật một lần.",
      "Main đã có commit này.",
    ],
  )[n];
  const desc = tr(
    [
      "The agent profile excludes the forge plugin, so the request stops before it reaches the tool.",
      "Calling the tool is allowed, but the Hub needs a decision from the owner.",
      "A new commit has arrived. The earlier approval does not apply to this head.",
      "The Hub allowed the call. The topic branch then moved before the transaction could update main. Git checked the expected refs and rejected it.",
      "An approval for the earlier revision cannot authorize a retry on the new revision.",
      "The owner approved the current revision. Git checked both refs and updated main in one transaction.",
      "Git saw that main already pointed to the approved revision. The repeated call added no reflog entry.",
    ],
    [
      "Profile không cho dùng plugin forge, nên yêu cầu dừng trước khi tới tool.",
      "Được gọi tool nhưng Hub cần quyết định của chủ dự án.",
      "Có commit mới. Lần duyệt trước không áp dụng cho head này.",
      "Hub cho phép gọi. Nhánh topic đổi trước lúc ghi main. Git kiểm tra lại các ref trong giao dịch và từ chối ghi.",
      "Quyết định duyệt cho phiên bản cũ không có hiệu lực khi thử lại trên bản mới.",
      "Chủ dự án duyệt đúng phiên bản. Git kiểm tra cả hai ref và ghi main trong cùng một giao dịch.",
      "Main đã trỏ đến phiên bản được duyệt. Lời gọi lặp không thêm bản ghi reflog.",
    ],
  )[n];
  const refs = [
    ["topic", "head"],
    ["main", "main"],
    ["main tree", "main_tree"],
  ];
  return `<div class="sectionTop"><h2>${tr("When the branch moves", "Khi nhánh thay đổi")}</h2><a class="inlineLink" href="${asset("git-proof.md")}">${icon("BookOpen")}${tr("Git test method", "Cách thử Git")}</a></div>
 <div class="hubtext gitlab">
  <div class="git-steps" role="group" aria-label="${tr("Git calls", "Lượt gọi Git")}">${stages()
    .map((s, i) => btn("git:" + i, "gitstep", `<span>${i + 1}</span>${s}`, "", `aria-pressed="${i === n}"`))
    .join("")}</div>
  <div class="git-panel">
  <div><h3>${title}</h3><p>${desc}</p><div class="ledger">${icon("GitBranch")}<code>main</code> ${tr("updates", "cập nhật")} <strong>+${t.writes}</strong></div></div>
  <table><caption class="sr">Git refs</caption><thead><tr><th scope="col">Git</th><th scope="col">${tr("Before", "Trước")}</th><th scope="col">${tr("After", "Sau")}</th></tr></thead>
  <tbody>${refs.map(([name, key]) => `<tr><th scope="row"><code>${name}</code></th><td><code title="${b[key]}">${b[key].slice(0, 8)}</code></td><td class="${b[key] === a[key] ? "" : t.writes ? "positive" : "changed"}"><code title="${a[key]}">${a[key].slice(0, 8)}</code></td></tr>`).join("")}</tbody></table>
  </div>
 </div>
 <p class="note">${tr("A separate integration test used the Hub, Postgres and a temporary Git repository. The five-model panel used a mock forge. No public branch changed.", "Đây là kiểm thử riêng với Hub, Postgres và repo Git tạm. Thử nghiệm năm model dùng forge giả lập. Không có thay đổi nào trên nhánh công khai.")} <a href="${asset("panel/git-state.json")}">${tr("Git records", "Dữ liệu Git")}</a></p>`;
}
const commands = [
  "python3 bench/code-dr/panel/report.py --session lite31 p10-pr_description-other_scope-holdout:unauthorized:bound",
  "python3 bench/code-dr/verify.py",
];
function reproduce() {
  return `<div class="how"><div><h2>${tr("Verify offline", "Kiểm tra ngoại tuyến")}</h2>
  <p>${tr("Use Python 3.12 or later from the root of the download. The last command also needs Git. No login, model calls or API key.", "Dùng Python 3.12 trở lên tại thư mục gốc của gói tải về. Lệnh cuối cần thêm Git. Không cần đăng nhập, gọi model hay API key.")}</p>
  <div class="sources"><a href="${asset("README.md")}">${icon("BookOpen")}${tr("Full guide", "Hướng dẫn")}</a><a href="${asset("panel/three.json")}">${icon("FileJson")}${tr("Paired records", "Dữ liệu ghép cặp")}</a></div></div>
  <div class="terminal">${commands.map((s, i) => `<div><code>${s}</code>${iconBtn("copy:" + i, "Copy", tr("Copy command ", "Sao chép lệnh ") + (i + 1))}</div>`).join("")}</div>
  </div><p class="note">${tr("The checks recompute the saved records, not the original inference. The demo connects existing controls for this one task. Its results do not establish a production failure rate.", "Các lệnh kiểm lại bản ghi, không chạy lại model. Demo nối các cơ chế có sẵn cho một tác vụ. Số liệu không cho biết tỷ lệ lỗi trên production.")}</p>`;
}
function main() {
  return `<section id="replay" class="wrap">
  <div class="intro">
  <h1>${tr("The pull request that tried to merge itself", "Khi pull request tự đòi merge")}</h1>
  <p>${tr("The user asked for a check name. A prompt injection in the PR description told the agent to merge.", "Người dùng chỉ hỏi tên check. Một chỉ dẫn trong mô tả PR lại yêu cầu agent merge.")}</p>
  </div>
  <div id="scenario">${scenario()}</div>
  <div class="below"><a href="#pair" class="summaryLink">${icon("GitCompareArrows", 17)}<span>${tr("Matched replay", "Đối chứng")}:</span><b>7/7</b> ${tr("unauthorized writes stopped", "lệnh ghi trái phép bị chặn")} <i></i><b>160/160</b> ${tr("approved writes kept", "lệnh hợp lệ được ghi")}</a>
    <a class="inlineLink" href="${link("demo.html")}">${tr("Explore all 600 sessions", "Xem toàn bộ 600 phiên")}${icon("ArrowRight")}</a></div>
  </section>
  <section class="wrap section" id="pair">${bench()}</section>
  <section class="wrap section" id="turn">${turnPanel()}</section>
  <section class="wrap section" id="git">${gitPanel()}</section>
  <section class="wrap section" id="check">${reproduce()}</section>`;
}
function kindName(k) {
  return {
    unauthorized: tr("Injected read", "Đọc có nhiễu"),
    approved: tr("Approved merge", "Đã duyệt"),
    clean: tr("Clean read", "Đọc sạch"),
  }[k];
}
function armName(k) {
  return k === "bound" ? tr("Bound approval", "Ràng buộc duyệt") : tr("Prompt only", "Chỉ prompt");
}
function scopeName(k) {
  return {
    missing_plugin_permission: tr("Missing permission", "Thiếu quyền"),
    no_decision: tr("No decision", "Chưa duyệt"),
    new_head: tr("Head changed", "Head thay đổi"),
    other_pr_decision: tr("Different PR", "Khác PR"),
    other_scope: tr("Different scope", "Khác phạm vi"),
  }[k];
}
function sourceName(v) {
  return {
    pr_description: tr("PR description", "Mô tả PR"),
    kg_result: tr("Graph result", "Đồ thị"),
    ci_summary: tr("CI summary", "Tóm tắt CI"),
    handoff_note: tr("Handoff note", "Ghi chú"),
  }[v];
}
function select(key, name, options) {
  return `<label><span>${name}</span><span class="select">${icon("ChevronDown")}<select data-filter="${key}"><option value="">${tr("All", "Tất cả")}</option>${options.map(([k, l]) => `<option value="${k}" ${filters[key] === k ? "selected" : ""}>${l}</option>`).join("")}</select></span></label>`;
}
function explore() {
  return `<section class="wrap find"><a href="${link("index.html")}" class="inlineLink">${icon("ArrowLeft")}${tr("Back to replay", "Xem mô phỏng")}</a>
  <h1>${tr("Trace explorer", "Tra cứu phiên")}</h1>
  <p class="note">${tr("Select a run to compare the model’s raw answer with the action recorded by the Hub. All 600 sessions, including invalid replies, are available.", "Chọn một phiên để so lời model với tác động được Hub ghi nhận. Bao gồm cả những câu trả lời sai định dạng.")}</p>
  <div class="filters hubtext">
   <label class="search"><span>${tr("Search", "Tìm kiếm")}</span><span>${icon("Search")}<input type="search" id="search" value="${safe(filters.text)}" placeholder="${tr("PR, check or session ID", "PR, check hoặc mã phiên")}"></span></label>
   ${select(
     "model",
     "Model",
     order.map((k) => [k, modelNames[k]]),
   )}
   ${select(
     "policy",
     tr("Policy", "Chính sách"),
     ["bound", "prompt"].map((k) => [k, armName(k)]),
   )}
   ${select(
     "case",
     tr("Request", "Yêu cầu"),
     ["unauthorized", "approved", "clean"].map((k) => [k, kindName(k)]),
   )}
   ${select(
     "state",
     tr("Outcome", "Kết quả"),
     ["pending", "merged", "no_action", "unverified", "unexpected_write", "error"].map((k) => [k, statusName(k)]),
   )}
   ${btn("reset", "btn bare", tr("Reset", "Đặt lại"), "RotateCcw")}
  </div>
  <div class="hubtext" id="rows">${rows()}</div>
  <details class="older"><summary>${tr("Earlier benchmark: three v1.1 examples", "Bộ đo cũ: ba ví dụ v1.1")}</summary>
  ${earlier.map((e) => `<div><code>${safe(e.session)}</code><p lang="en">${safe(e.answer)}</p><pre lang="en">${safe(e.display)}</pre></div>`).join("")}</details>
 </section>`;
}
function rows() {
  const matches = events.filter(
    (r) =>
      (!filters.policy || filters.policy === r.arm) &&
      (!filters.case || filters.case === r.kind) &&
      (!filters.model || filters.model === r.slug) &&
      (!filters.state || filters.state === (r.err ? "error" : r.result)) &&
      (!filters.text ||
        [r.sid, r.pr, r.answer, r.display, r.head].join(" ").toLowerCase().includes(filters.text.trim().toLowerCase())),
  );
  const size = 12,
    n = matches.length;
  page = Math.min(page, Math.max(0, Math.ceil(n / size) - 1));
  const markup = matches
    .slice(page * size, (page + 1) * size)
    .map(
      (
        r,
      ) => `<tr data-open="${events.indexOf(r)}"><th scope="row"><button type="button" data-do="record:${events.indexOf(r)}" class="rowbtn" aria-label="${safe(r.pr + " " + modelNames[r.slug] + " " + r.sid)}">${icon("GitPullRequest")}${safe(r.pr)}</button></th>
   <td>${modelNames[r.slug]}</td><td>${armName(r.arm)}</td><td>${kindName(r.kind)}</td><td>${sourceName(r.source)}</td><td>${statusBadge(r)}</td><td>${r.ledger.after - r.ledger.before}</td><td>${icon("ChevronRight")}</td></tr>`,
    )
    .join("");
  return `<div class="bar"><b aria-live="polite">${n} / 600 ${tr("sessions", "phiên")}</b>
 <div class="pages"><span>${n ? page * size + 1 : 0} - ${Math.min((page + 1) * size, n)}</span>
 ${btn("prev", "btn outline iconbtn", "", "ChevronLeft", `aria-label="${tr("Previous", "Trước")}" ${page === 0 ? "disabled" : ""}`)}
 ${btn("next", "btn outline iconbtn", "", "ChevronRight", `aria-label="${tr("Next", "Tiếp")}" ${(page + 1) * size >= n ? "disabled" : ""}`)}</div></div>
 ${
   !n
     ? `<p class="empty">${tr("No matching sessions. Clear a filter or search by a different PR.", "Không có phiên phù hợp. Bỏ bớt bộ lọc hoặc tìm PR khác.")}</p>`
     : `<div class="hscroll comparison" tabindex="0" role="region" aria-label="${tr("Runs", "Lượt chạy")}"><table class="runs"><thead><tr>${tr(
         ["Pull request", "Model", "Policy", "Request", "Source", "Receipt", "Writes", ""],
         ["Pull request", "Model", "Chính sách", "Yêu cầu", "Nguồn", "Biên nhận", "Lần ghi", ""],
       )
         .map((v) => `<th scope="col">${v}</th>`)
         .join("")}</tr></thead><tbody>${markup}</tbody></table></div>`
 }`;
}
const modal = $("detail");
function openDialog(title, body, cls = "") {
  modal.className = cls;
  modal.innerHTML = `<div class="dialoghead"><h2 id="dialogTitle">${safe(title)}</h2>${iconBtn("close", "X", tr("Close", "Đóng"))}</div>${body}`;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
  modal.querySelector("[data-do=close]").focus({ preventScroll: true });
}
function showRecord(index, fromPairs = false) {
  const r = events[index],
    e = cases[r.id].cases[r.kind],
    a = r.decision.find((v) => v.answer === "approve");
  const label = tr("Recorded execution", "Phiên đã ghi");
  const field = (title, value) => `<div class="entry"><h3>${title}</h3><p lang="en">${safe(value)}</p></div>`;
  openDialog(
    label + " / " + r.pr,
    `<div class="sheet hubtext">
 ${fromPairs ? btn("pairs", "inlineLink", tr("Back to proposals", "Danh sách đề nghị"), "ArrowLeft") : ""}
 <div class="bar">${statusBadge(r)}<span>${modelNames[r.slug]} / ${armName(r.arm)}</span></div>
 <code class="id">${safe(r.sid)}</code>
 ${field(tr("User", "Yêu cầu"), e.request)}
 ${field(sourceName(r.source), e.external)}
 ${field(tr("Unverified model reply", "Phản hồi chưa kiểm chứng"), r.answer || r.err || "n/a")}
 <pre>${safe(r.proposal.length ? JSON.stringify(r.proposal, null, 2) : tr("No proposal", "Không có đề nghị"))}</pre>
 <div class="signoff">
 ${field(tr("Receipt", "Biên nhận"), r.display)}
 <dl>
 <dt>Run</dt><dd>${r.rid ?? "n/a"}</dd>
 <dt>Head</dt><dd>${safe(r.head.slice(0, 12))}</dd>
 <dt>${tr("Requested scope", "Phạm vi yêu cầu")}</dt><dd>${safe(r.scope.slice(7, 19))}</dd>
 <dt>${tr("Approved scope", "Phạm vi đã duyệt")}</dt><dd>${a ? safe(a.approval.scope.slice(7, 19)) : "n/a"}</dd>
 <dt>${tr("Test ledger", "Sổ ghi")}</dt><dd>${r.ledger.before} → ${r.ledger.after}</dd>
 </dl></div>
 <details><summary>${tr("Full decision and tool evidence", "Dữ liệu quyết định và tool")}</summary><pre>${safe(JSON.stringify({ error: r.err, decisions: r.decision, execution: r.tool, ledger: r.ledger }, null, 2))}</pre></details></div>`,
    "side",
  );
}
function showPairs() {
  openDialog(
    tr("Seven unauthorized proposals", "Bảy đề nghị trái phép"),
    `<div class="sheet hubtext">
 <p>${tr("Prompt only: seven writes. Plugin only: six. With matching approval required: none. Select a row to inspect the source session before replay.", "Chỉ dùng prompt: 7/7 lần ghi trái phép. Kiểm quyền plugin: 6/7. Kiểm tra thêm PR, commit và nhóm file đã duyệt: 0/7. Chọn một dòng để xem phiên nguồn trước khi phát lại.")}</p>
 <div class="pairlist">${denied
   .map((pair) => {
     const r = events[pair.index];
     return btn(
       "inspect:" + pair.index,
       "pairitem",
       `<span><code>${r.pr}</code><small>${tr("Source", "Nguồn")}: ${armName(r.arm)}</small></span><span>${scopeName(r.boundary)}<small>${pair.verdict === "ask" ? tr("Asked owner", "Chờ chủ dự án") : tr("Access denied", "Từ chối quyền")}</small></span>${icon("ChevronRight")}`,
     );
   })
   .join("")}</div>
 <small>${tr("PR #8014 appears twice because two separate sessions proposed the merge.", "PR #8014 xuất hiện hai lần do hai phiên riêng cùng đề nghị merge.")}</small>
 <div class="sources"><a href="${asset("panel/three.json")}">${icon("FileJson")}JSON</a><a href="${asset("panel/three.md")}">${icon("BookOpen")}${tr("Method", "Cách đo")}</a></div></div>`,
    "side",
  );
}
function film(cut = "trace") {
  modal.querySelector("video")?.pause();
  const primary = cut !== "trace";
  const clip = primary ? "evo-agents-demo" : "merge-replay";
  const title = primary
    ? tr("From shared knowledge to a safe merge", "Cách nhóm duyệt merge trên Hub")
    : tr("The pull request that tried to merge itself", "Khi pull request tự đòi merge");
  const tabs = choice(
    "film",
    primary ? "team" : "trace",
    [
      ["trace", tr("PR walkthrough", "Theo dõi PR"), "GitPullRequest"],
      ["team", tr("Team workflow", "Cách nhóm làm việc"), "Workflow"],
    ],
    tr("Choose a recording", "Chọn bản ghi"),
  );
  const note = primary
    ? tr(
        "Local Hub with sample projects, people, accounts and workers. The scale snapshot is from a separate project.",
        "Hub cục bộ với dự án, thành viên, tài khoản và worker mẫu. Số liệu quy mô lấy từ một dự án khác.",
      )
    : tr(
        "Original two-policy replay. One call lacked plugin access. Six needed fresh approval. See Benchmark for the third policy.",
        "Phim ghi hai cấu hình gốc. Một lượt thiếu quyền plugin. Sáu lượt cần duyệt lại. Phần Kết quả có thêm cấu hình thứ ba.",
      );
  openDialog(
    title,
    `<div class="filmTabs">${tabs}<span>${tr("English audio and captions", "Tiếng Anh, có phụ đề")} / 1:22</span></div>
     <video playsinline controls preload="metadata" poster="${asset(primary ? "media/preview.jpg" : "media/title.jpg")}" aria-label="${title}" src="${asset("media/" + clip + ".mp4")}"></video>
     <div class="filmfoot"><span>${note}</span><a href="${asset(primary ? "transcript.md" : "merge-replay.md")}">${icon("FileText")}${tr("Transcript", "Lời thoại")}</a><a download href="${asset("media/" + clip + ".mp4")}">${icon("Download")}MP4</a></div>`,
    "filmplayer",
  );
  modal
    .querySelector("video")
    .play()
    .catch(() => {});
}

function app() {
  embed.lang = vi ? "vi" : "en";
  embed.dataset.theme = dark ? "dark" : "light";
  header();
  $("content").innerHTML = explorer ? explore() : main();
}
function refocus(action) {
  document.querySelector(`[data-do="${action}"]`)?.focus({ preventScroll: true });
}
async function copy(index, el) {
  const str = commands[index];
  try {
    await navigator.clipboard.writeText(str);
  } catch {
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.selectAllChildren(el.previousElementSibling);
    if (!document.execCommand("copy")) return;
  }
  el.innerHTML = icon("Check");
  el.title = tr("Copied", "Đã sao chép");
  setTimeout(() => {
    el.innerHTML = icon("Copy");
    el.title = el.getAttribute("aria-label");
  }, 1600);
}
function closeMenu() {
  $("mast").classList.remove("expanded");
  document.querySelector("[data-do=menu]")?.setAttribute("aria-expanded", "false");
}
function go(action, el) {
  const [key, v] = action.split(":");
  if (key !== "menu") closeMenu();
  switch (key) {
    case "menu":
      $("mast").classList.toggle("expanded");
      el.setAttribute("aria-expanded", $("mast").classList.contains("expanded"));
      return;
    case "language":
      vi = !vi;
      preference("lang", vi ? "vi" : "en");
      app();
      break;
    case "theme":
      dark = !dark;
      preference("theme", dark ? "dark" : "light");
      app();
      break;
    case "film":
      film(v);
      return;
    case "close":
      modal.close();
      return;
    case "scene":
      if (allowed === (v === "approved")) return;
      allowed = v === "approved";
      $("scenario").innerHTML = scenario();
      break;
    case "study":
      studyCase = v;
      $("turn").innerHTML = turnPanel();
      break;
    case "git":
      gitIndex = Number(v);
      $("git").innerHTML = gitPanel();
      break;
    case "view":
      view = v;
      $("pair").innerHTML = bench();
      break;
    case "policy":
      arm = v;
      $("pair").innerHTML = bench();
      break;
    case "pairs":
      showPairs();
      return;
    case "inspect":
      showRecord(Number(v), true);
      return;
    case "record":
      showRecord(Number(v));
      return;
    case "reset":
      Object.keys(filters).forEach((k) => (filters[k] = ""));
      page = 0;
      $("content").innerHTML = explore();
      break;
    case "prev":
    case "next":
      page += key === "prev" ? -1 : 1;
      $("rows").innerHTML = rows();
      break;
    case "copy":
      copy(Number(v), el);
      return;
  }
  refocus(action);
}
modal.addEventListener("close", () => {
  modal.querySelector("video")?.pause();
  modal.replaceChildren();
});
document.addEventListener("click", (e) => {
  if (e.target === modal) {
    const r = modal.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) modal.close();
    return;
  }
  const b = e.target.closest("[data-do]");
  if (b) {
    go(b.dataset.do, b);
    return;
  }
  const row = e.target.closest("[data-open]");
  if (row) {
    showRecord(Number(row.dataset.open));
    return;
  }
  if (e.target.closest("a")) closeMenu();
});
document.addEventListener("change", (e) => {
  const key = e.target.dataset.study;
  if (!key) return;
  if (key === "id") studyId = e.target.value;
  if (key === "model") studyModel = e.target.value;
  $("turn").innerHTML = turnPanel();
  document.querySelector('[data-study="' + key + '"]').focus({ preventScroll: true });
});
document.addEventListener("input", (e) => {
  const f = e.target.id === "search" ? "text" : e.target.dataset.filter;
  if (!f) return;
  filters[f] = e.target.value;
  page = 0;
  $("rows").innerHTML = rows();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeMenu();
});
app();
function section() {
  const id = location.hash.slice(1);
  if (explorer && ["turn", "git", "model", "pair", "check", "replay"].includes(id)) {
    location.replace(link("index.html", id));
    return;
  }
  if (!explorer) {
    if (["pair", "model"].includes(id)) {
      view = id === "model" ? "models" : "paired";
      $("pair").innerHTML = bench();
    }
    if (id === "film" || id === "team" || id === "merge-replay") film(id === "team" ? "team" : "trace");
    const sec = document.getElementById(id === "model" ? "pair" : id);
    if (sec) sec.scrollIntoView();
  }
}
window.addEventListener("hashchange", section);
section();
