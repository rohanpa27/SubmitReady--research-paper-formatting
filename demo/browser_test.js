// Drives the built demo in a real browser. Run in CI:  node demo/browser_test.js http://localhost:8000
const { chromium } = require("playwright");
(async () => {
  const base = process.argv[2], errors = [];
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1100, height: 900 } });
  page.on("pageerror", (e) => { errors.push(e.message); console.log("PAGEERROR", e.message.slice(0, 600)); });
  page.on("console", (m) => { if (m.type() === "error" || m.type() === "warning" || /Traceback|Error/.test(m.text())) console.log("CONSOLE", m.text().slice(0, 600)); });
  page.on("requestfailed", (r) => console.log("REQUESTFAILED", r.url(), r.failure() && r.failure().errorText));
  page.setDefaultTimeout(30000);
  const step = async (name, fn) => { try { await fn(); console.log("PASS", name); } catch (e) {
    console.log("FAIL", name, e.message.split("\n")[0]); errors.push(name);
    console.log("  SCREEN", (await page.innerText("#view").catch(() => "")).replace(/\s+/g, " ").slice(0, 700));
  } };
  const see = (text) => page.waitForSelector(`text=${text}`);
  await page.goto(base);
  await step("starts", async () => {
    await page.waitForFunction(() => document.querySelector("#journal") || /could not start/.test(document.getElementById("status")?.textContent || ""), null, { timeout: 180000 });
    if (!(await page.$("#journal"))) throw new Error("start failed");
  });
  if (errors.length) {  // nothing else can pass, so stop here and say why
    console.log("STATUS", (await page.textContent("#status").catch(() => "")).slice(0, 1500));
    await browser.close();
    process.exit(1);
  }
  await step("check a sample paper", async () => {
    await page.click("[data-demo=sample]");
    await page.selectOption("#journal", "frontiers");
    await page.click('button:has-text("Check my paper")');
    await see("Readiness report"); await see("Manuscript health");
  });
  const job = async () => page.evaluate(() => document.body.dataset.page);
  let report;
  await step("compare journals", async () => { report = await job(); await page.click("text=Where else does it fit?"); await see("Rules met"); await page.click("text=Back to the report"); });
  await step("pro: format and download", async () => {
    await page.click("[data-demo=pro]");
    await page.click('button:has-text("Create formatted copy")'); await see("Your formatted copy is ready");
    const [download] = await Promise.all([page.waitForEvent("download"), page.click("text=Download .docx")]);
    if (!download.suggestedFilename().endsWith(".docx")) throw new Error("bad name " + download.suggestedFilename());
  });
  await step("pro: retraction check reaches Crossref", async () => { await page.click('button:has-text("Check for retracted references")'); await see("Retraction check"); await see("looked up in Crossref"); });
  await step("pro: missing DOIs", async () => { await page.click('button:has-text("Find missing DOIs")'); await see("searched in Crossref"); });
  await step("pro: anonymize", async () => { await page.click("text=Anonymize for review"); await page.click('button:has-text("Create anonymized copy")'); await see("Your copy is ready"); });
  await step("pro: submission files", async () => {
    await page.click("text=Back to the report"); await page.click("a:has-text('Build submission files')");
    await page.fill("#review", "Reviewer 1\n1. Please clarify the sample size.");
    await page.click('button:has-text("Build submission files")'); await see("Your files are ready"); await see("Figures/Figure 1.jpg");
    const [download] = await Promise.all([page.waitForEvent("download"), page.click("text=Download all files")]);
    if (!download.suggestedFilename().endsWith(".zip")) throw new Error("bad name " + download.suggestedFilename());
  });
  await step("journal library and search", async () => { await page.click('nav >> text=Journals'); await page.fill('input[name=q]', "plos"); await page.click('button:has-text("Search")'); await page.waitForFunction(() => (document.body.dataset.page || "").includes("q=plos")); await page.click("text=PLOS ONE"); await see("formatting requirements"); });
  await step("add a journal from pasted text", async () => {
    await page.click('nav >> text=Journals'); await page.click("text=Add a journal");
    await page.fill("#name", "Journal of Demos");
    await page.fill("#text", "Manuscripts must be double-spaced. The abstract should not exceed 250 words. Include continuous line numbers. ".repeat(4));
    await page.click('button:has-text("Read the guidelines")'); await see("Journal of Demos formatting requirements");
  });
  await step("statement builder", async () => { await page.click("nav >> text=Statements"); await page.fill("#authors", "A. Example"); await see("Competing interests"); await page.locator("#roles input").first().check(); await see("A. Example: Conceptualization."); await page.fill("#title", "A study"); await see("Please consider our manuscript"); });
  await step("pricing and account", async () => { await page.click("nav >> text=Pricing"); await see("$10"); await page.click("nav >> text=Account"); await see("Pro plan"); });
  await step("LaTeX check with a .bib file", async () => {
    await page.click("a.logo");
    await page.setInputFiles("#manuscript", { name: "p.tex", mimeType: "text/x-tex", buffer: Buffer.from("\\documentclass{article}\\title{A study}\\begin{document}\\section{Introduction}Known \\cite{a}.\\end{document}") });
    await page.setInputFiles("#bib", { name: "r.bib", mimeType: "text/plain", buffer: Buffer.from("@article{a, author={Smith, J}, title={A thing}, year=2020}") });
    await page.selectOption("#journal", "plos-one");
    await page.click('button:has-text("Check my paper")');
    await see("LaTeX check"); await see("Your one reference is cited.");
  });
  await step("add a journal while checking a paper", async () => {
    await page.click("a.logo");
    await page.check('input[name=source][value=new]');
    await page.fill("#new_name", "Journal of One Step");
    await page.fill("#new_text", "Manuscripts must be double-spaced. The abstract should not exceed 250 words. Include continuous line numbers. ".repeat(4));
    await page.setInputFiles("#manuscript", { name: "p.tex", mimeType: "text/x-tex", buffer: Buffer.from("\\documentclass{article}\\begin{document}\\section{Introduction}Hello.\\end{document}") });
    await page.click('button:has-text("Check my paper")');
    await see("checked for"); await see("Journal of One Step");
  });
  await step("owner dashboard", async () => { await page.click("[data-demo=admin]"); await see("Reported problems"); });
  console.log("page errors:", errors);
  await browser.close();
  process.exit(errors.length ? 1 : 0);
})();
