// Small conveniences only; every page works without this file.
(function () {
  var drop = document.getElementById("drop");
  if (drop) {
    var input = drop.querySelector("input"), label = drop.querySelector("[data-filename]");
    var bib = document.querySelector("[data-bib]");
    if (bib) bib.hidden = true;  // only asked for once a .tex file is chosen
    var show = function () {
      if (!input.files.length) return;
      label.textContent = input.files[0].name;
      if (bib) bib.hidden = !/\.tex$/i.test(input.files[0].name);
    };
    input.addEventListener("change", show);
    ["dragenter", "dragover"].forEach(function (e) { drop.addEventListener(e, function (ev) { ev.preventDefault(); drop.classList.add("over"); }); });
    ["dragleave", "drop"].forEach(function (e) { drop.addEventListener(e, function (ev) { ev.preventDefault(); drop.classList.remove("over"); }); });
    drop.addEventListener("drop", function (ev) { if (ev.dataTransfer.files.length) { input.files = ev.dataTransfer.files; show(); } });
  }
  var choice = document.querySelector("[data-choice]");
  if (choice) {
    var pickPanel = function () {
      var mode = choice.querySelector("input:checked").value;
      document.querySelectorAll("[data-panel]").forEach(function (panel) {
        var on = panel.dataset.panel === mode;
        panel.hidden = !on;
        panel.querySelectorAll("input,select,textarea").forEach(function (field) { field.disabled = !on; });
      });
      document.getElementById("journal").required = mode === "library";
      document.getElementById("new_name").required = mode === "new";
    };
    choice.addEventListener("change", pickPanel);
    pickPanel();
  }
  var filter = document.querySelector("[data-filter]");
  if (filter) {
    var select = document.querySelector(filter.dataset.filter);
    var all = Array.prototype.slice.call(select.options);
    filter.hidden = false;
    filter.addEventListener("input", function () {
      var q = filter.value.toLowerCase();
      select.replaceChildren.apply(select, all.filter(function (o) { return !o.value || o.text.toLowerCase().indexOf(q) > -1; }));
      if (q && select.options.length > 1) select.selectedIndex = 1;
    });
  }
  document.querySelectorAll("form[data-busy]").forEach(function (form) {
    form.addEventListener("submit", function () {
      var button = form.querySelector("button.btn");
      if (button) { button.textContent = form.dataset.busy; button.setAttribute("aria-busy", "true"); setTimeout(function () { button.disabled = true; }, 0); }
    });
  });
  document.querySelectorAll("[data-print]").forEach(function (button) {
    button.hidden = false;
    button.addEventListener("click", function () { window.print(); });
  });
  window.addEventListener("pageshow", function (e) { if (e.persisted) location.reload(); });
})();
