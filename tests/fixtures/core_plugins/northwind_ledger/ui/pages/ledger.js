// The ledger page of northwind-ledger: the project's entries through the bridge evo-plugin/1 (window.evo, the hub's
// UI kit 1), its words from i18n/<locale>.js, which the kit loads, the theme and the frame's height the kit's own.
// Receipts are images of the plugin's files: the bridge carries a file the page sends as a Blob, and answers an image
// route with a Blob, which the page shows by a blob: URL (its CSP allows img-src blob:, and it fetches nothing).
(function () {
  "use strict";
  var evo = window.evo;

  function showReceipts() {
    return evo.route("receipts").then(function (answer) {
      var list = document.getElementById("receipts");
      list.textContent = "";
      answer.body.receipts.forEach(function (receipt) {
        evo.route("receipts/" + receipt.name).then(function (image) {
          var shown = document.createElement("img");
          shown.alt = receipt.name;
          shown.width = 96;
          shown.src = URL.createObjectURL(image.body);
          list.appendChild(shown);
        });
      });
    });
  }

  evo.ready.then(function () {
    document.querySelectorAll("[data-i18n]").forEach(function (node) {
      node.textContent = evo.t(node.getAttribute("data-i18n"));
    });
    return evo.route("entries").then(function (answer) {
      var entries = answer.body.entries;
      var body = document.querySelector("#entries tbody");
      entries.forEach(function (entry) {
        var row = document.createElement("tr");
        [entry.memo, (entry.amount_cents / 100).toFixed(2), entry.due_on || ""].forEach(function (value, index) {
          var cell = document.createElement("td");
          if (index === 2) cell.className = "evo-hide-sm";
          cell.textContent = value;
          row.appendChild(cell);
        });
        body.appendChild(row);
      });
      document.getElementById("empty").hidden = entries.length > 0;
      return showReceipts();
    });
  });
  document.getElementById("receipt").addEventListener("change", function (event) {
    var file = event.target.files[0];
    if (!file) return;
    evo.route("receipts", { method: "POST", body: file }).then(function (answer) {
      if (answer.status !== 201) {
        evo.toast((answer.body && answer.body.message) || evo.t("not_kept"), "error");
        return;
      }
      evo.toast(evo.t("kept"), "success");
      return showReceipts();
    });
  });
  document.getElementById("remind").addEventListener("click", function () {
    evo.route("remind", { method: "POST", body: {} }).then(function (answer) {
      evo.toast(evo.t("sent", { count: answer.body.sent }), "success");
    });
  });
})();
