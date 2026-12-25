// Drive the real `pcst ui` page in jsdom and save the rendered DOM at a few moments, for the demo video.
// No browser could be installed where the video was made, so the DOM (built by the page's own JavaScript from the
// live server's data) is saved here and rendered to images by WeasyPrint in demo_video.py.
//
//   node scripts/video/ui_snapshots.js http://localhost:8799/ OUTDIR SESSION [SELF_REPORT_SESSION]
const { JSDOM } = require("jsdom");
const fs = require("fs");
const path = require("path");
const [base, outDir, session, selfSession] = process.argv.slice(2);
const sleep = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  const dom = await JSDOM.fromURL(base, {
    runScripts: "dangerously", pretendToBeVisual: true,
    beforeParse(w) {
      w.fetch = (u, o) => fetch(new URL(u, base), o);
      w.navigator.clipboard = { writeText: async () => {} };
      w.HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
      w.HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
    },
  });
  const w = dom.window, d = w.document;
  const save = name => {
    // carry the live form state into attributes, which is what a saved DOM keeps
    d.querySelectorAll("select").forEach(sel => sel.querySelectorAll("option").forEach(o => o.toggleAttribute("selected", o.selected)));
    d.querySelectorAll("input").forEach(i => i.type === "checkbox" ? i.toggleAttribute("checked", i.checked) : i.setAttribute("value", i.value));
    const html = "<!doctype html>" + d.documentElement.outerHTML.replace(/<script[\s\S]*?<\/script>/g, "");
    fs.writeFileSync(path.join(outDir, name + ".html"), html);
  };
  await sleep(800);
  await w.openSession(session); await sleep(700);
  save("1-state");
  const first = d.querySelector(".item"); first.classList.add("showprov");
  const second = d.querySelectorAll(".item")[1]; if (second) second.classList.add("showprov");
  save("2-provenance");
  d.getElementById("tgt").value = "claude"; d.getElementById("bud").value = "350";
  d.getElementById("tgt").dispatchEvent(new w.Event("change")); await sleep(700);
  save("3-handoff");
  if (selfSession) {
    await w.openSession(selfSession); await sleep(700);
    save("4-self-report");
  }
  w.close();
})().catch(e => { console.error(e); process.exit(1); });
