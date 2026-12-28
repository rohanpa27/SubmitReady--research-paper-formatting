// Turns clicks and form posts into calls on the app running inside Pyodide.
(async function () {
  var view = document.getElementById("view"), status = document.getElementById("status");
  var py, bridge, current = "/";
  try {
    py = await loadPyodide();
    await py.loadPackage(["lxml", "fastapi", "jinja2", "micropip", "Pillow"]);
    await py.pyimport("micropip").install(["python-docx==1.2.0", "python-multipart"]);
    var bundle = await (await fetch("app.zip")).arrayBuffer();
    py.unpackArchive(bundle, "zip", { extractDir: "/srv" });
    py.runPython("import sys; sys.path.insert(0, '/srv'); import bridge; bridge.start()");
    bridge = py.pyimport("bridge");
  } catch (e) {
    status.textContent = "The demo could not start: " + e.message;
    throw e;
  }

  async function call(method, url, body, type) {
    var result = await bridge.handle_async(method, url, py.toPy(body || new Uint8Array()), type || "");
    var parts = result.toJs({ dict_converter: Object.fromEntries });
    result.destroy();
    return { status: parts[0], headers: parts[1], body: parts[2] };
  }

  function save(response, fallback) {
    var header = response.headers["content-disposition"] || "";
    var encoded = header.match(/filename\*=utf-8''([^;]+)/i), plain = header.match(/filename="([^"]+)"/);
    var link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([response.body], { type: response.headers["content-type"] }));
    link.download = encoded ? decodeURIComponent(encoded[1]) : plain ? plain[1] : fallback;
    document.body.appendChild(link); link.click(); link.remove();
  }

  async function show(url, method, body, type) {
    var requested = url;
    var response = await call(method || "GET", url, body, type);
    for (var i = 0; i < 5 && response.status === 303; i++) {
      url = response.headers.location;
      response = await call("GET", url);
    }
    if (response.headers["content-disposition"]) return save(response, "manuscript.docx");
    var doc = new DOMParser().parseFromString(new TextDecoder().decode(response.body), "text/html");
    var scripts = Array.from(doc.querySelectorAll("script[src]")).map(function (s) { return s.getAttribute("src"); });
    doc.querySelectorAll("script").forEach(function (s) { s.remove(); });
    view.replaceChildren.apply(view, Array.from(doc.body.childNodes));
    document.title = doc.title + " (demo)";
    // a failed form post has no page of its own to come back to
    if (!(method === "POST" && response.status >= 400 && url === requested)) current = url.split("#")[0];
    if (location.hash !== "#" + current) history.pushState(null, "", "#" + current);
    scripts.forEach(function (src) {
      var tag = document.createElement("script");
      tag.src = src.replace(/^\/static\//, "");
      view.appendChild(tag);
    });
    var anchor = url.split("#")[1], target = anchor && document.getElementById(anchor);
    if (target) target.scrollIntoView(); else window.scrollTo(0, 0);
    document.body.dataset.page = current;
  }

  document.addEventListener("click", function (e) {
    var link = e.target.closest("a[href]");
    if (link && link.getAttribute("href").startsWith("/")) { e.preventDefault(); show(link.getAttribute("href")); }
  });

  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (form.id === "statements") return;
    e.preventDefault();
    var data = new FormData(form, e.submitter), action = form.getAttribute("action") || current;
    var method = (form.getAttribute("method") || "get").toUpperCase();
    setTimeout(async function () {
      if (method === "GET") return show(action.split("?")[0] + "?" + new URLSearchParams(data));
      var hasFile = !!form.querySelector("input[type=file]");
      var request = new Request("https://demo.local/", { method: "POST", body: hasFile ? data : new URLSearchParams(data) });
      show(action, "POST", new Uint8Array(await request.arrayBuffer()), request.headers.get("content-type"));
    }, 30);
  });

  document.getElementById("demobar").addEventListener("click", async function (e) {
    var action = e.target.dataset.demo;
    if (!action) return;
    if (action === "sample") {
      var go = function () {
        var input = document.getElementById("manuscript"), data = bridge.sample_paper();
        var transfer = new DataTransfer();
        transfer.items.add(new File([data.toJs()], "sample-paper.docx"));
        data.destroy();
        input.files = transfer.files;
        input.dispatchEvent(new Event("change"));
      };
      if (!document.getElementById("manuscript")) await show("/");
      go();
    } else {
      bridge.demo_account(action);
      show(action === "admin" ? "/admin" : current);
    }
  });

  window.addEventListener("popstate", function () { show(location.hash.slice(1) || "/"); });
  document.getElementById("demobar").hidden = false;
  show(location.hash.slice(1) || "/");
})();
