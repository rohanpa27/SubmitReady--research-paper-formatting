// Builds declaration text from the author's own answers. Nothing leaves the browser.
(function () {
  var ROLES = ["Conceptualization", "Data curation", "Formal analysis", "Funding acquisition", "Investigation",
    "Methodology", "Project administration", "Resources", "Software", "Supervision", "Validation",
    "Visualization", "Writing – original draft", "Writing – review & editing"];
  var $ = function (id) { return document.getElementById(id); };
  var chosen = {};
  function names() { return $("authors").value.split("\n").map(function (n) { return n.trim(); }).filter(Boolean); }
  function drawRoles() {
    var box = $("roles"); box.replaceChildren();
    names().forEach(function (name) {
      var set = document.createElement("fieldset"), legend = document.createElement("legend");
      legend.textContent = name; set.appendChild(legend);
      ROLES.forEach(function (role) {
        var label = document.createElement("label"), input = document.createElement("input");
        label.className = "check"; input.type = "checkbox";
        input.checked = !!(chosen[name] && chosen[name][role]);
        input.addEventListener("change", function () { (chosen[name] = chosen[name] || {})[role] = input.checked; write(); });
        label.append(input, " " + role); set.appendChild(label);
      });
      box.appendChild(set);
    });
  }
  function end(text) { return /[.!?]$/.test(text) ? text : text + "."; }
  function write() {
    var out = [];
    var credit = names().map(function (name) {
      var roles = ROLES.filter(function (r) { return chosen[name] && chosen[name][r]; });
      return roles.length ? name + ": " + roles.join(", ") + "." : "";
    }).filter(Boolean);
    if (credit.length) out.push("Author contributions\n" + credit.join(" "));
    var funding = $("funding").value.trim();
    out.push("Funding\n" + (funding ? end("This work was supported by " + funding) : "This research received no specific grant from any funding agency in the public, commercial, or not-for-profit sectors."));
    var coi = $("coi").value.trim();
    out.push("Competing interests\n" + (coi ? end(coi) : "The authors declare no competing interests."));
    var link = $("link").value.trim();
    var data = { request: "The data supporting this study are available from the corresponding author on reasonable request.",
      repo: end("The data supporting this study are openly available at " + (link || "[add link]")),
      paper: "All data supporting this study are included in the article and its supplementary files.",
      none: "No new data were created or analysed in this study." }[$("data").value];
    if (data) out.push("Data availability\n" + data);
    $("output").textContent = out.join("\n\n");
    letter(coi);
  }
  function letter(coi) {
    var title = $("title").value.trim();
    $("letterbox").hidden = !title;
    if (!title) return;
    var journal = $("journal").value.trim() || "[journal name]", type = $("type").value;
    var finding = $("finding").value.trim(), fit = $("fit").value.trim(), sender = $("sender").value.trim();
    var body = ["Dear Editor,",
      "Please consider our manuscript, “" + title + "”, for publication in " + journal + " as " + (/^[aeiou]/.test(type) ? "an " : "a ") + type + "."];
    if (finding) body.push(end(finding));
    if (fit) body.push(end(fit));
    var statements = [];
    if ($("exclusive").checked) statements.push("This manuscript has not been published and is not under consideration elsewhere.");
    if ($("approved").checked) statements.push("All authors have read and approved the submitted version.");
    statements.push(coi ? end(coi) : "The authors declare no competing interests.");
    body.push(statements.join(" "), "Thank you for your consideration.", "Yours sincerely,\n" + (sender || "[your name]"));
    $("letter").textContent = body.join("\n\n");
  }
  function copier(button, source) {
    var label = $(button).textContent;
    $(button).addEventListener("click", function () {
      navigator.clipboard.writeText($(source).textContent).then(function () { $(button).textContent = "Copied"; setTimeout(function () { $(button).textContent = label; }, 1500); });
    });
  }
  $("authors").addEventListener("input", function () { drawRoles(); write(); });
  ["funding", "coi", "data", "link", "title", "journal", "type", "finding", "fit", "sender", "exclusive", "approved"].forEach(function (id) { $(id).addEventListener("input", write); });
  $("statements").addEventListener("submit", function (e) { e.preventDefault(); });
  copier("copy", "output");
  copier("copyletter", "letter");
  write();
})();
