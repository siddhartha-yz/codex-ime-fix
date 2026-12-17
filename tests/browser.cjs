const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { chromium } = require("playwright-core");
const patched = process.argv[2] === "patched";
const sleep = (n) => new Promise((r) => setTimeout(r, n));
async function test(browser) {
  const page = await browser.newPage();
  page.on("pageerror", (err) => {
    throw err;
  });
  await page.goto(pathToFileURL(path.resolve("fixture.html")).href);
  const c = await page.context().newCDPSession(page);
  const state = () =>
    page.evaluate(() => ({
      doc: v.state.doc.textContent,
      dom: v.dom.outerHTML,
      composing: v.composing,
      pred: pred.IE(v),
      starts,
    }));
  const key = (key, code) =>
    c.send("Input.dispatchKeyEvent", {
      type: "rawKeyDown",
      key,
      windowsVirtualKeyCode: code,
    });
  const ime = (text) =>
    c.send("Input.imeSetComposition", {
      text,
      selectionStart: 0,
      selectionEnd: 0,
    });
  const put = (text) => c.send("Input.insertText", { text });
  const suggestion = "测试一下 Tab 补全";
  const fresh = async (s = suggestion) => {
    await page.evaluate((text) => setup(text), s);
    const q = await state();
    assert.equal(q.pred, s || null);
    assert.equal(q.doc, "");
    assert.equal(q.dom.includes("data-cumberbatch"), !!s);
  };
  const check = async (expected) => {
    await sleep(60);
    const r = await state();
    assert.equal(r.doc, expected);
    assert.equal(r.composing, false);
    if (expected) assert.equal(r.pred, null);
    return r;
  };
  const compose = async (seq, commit) => {
    for (const a of seq) {
      await ime(a);
      await sleep(40);
    }
    await put(commit);
  };
  for (const [name, pre, fin] of [
    ["reported", ["能", "你", "你会", "你哈", "你好"], "你好"],
    ["women", ["我", "我", "我们", "我么", "我们"], "我们"],
    [
      "zhongguo",
      ["在", "这", "中", "中", "中", "中国", "中古", "中国"],
      "中国",
    ],
    ["legitimate repeat", ["人", "人", "人人"], "人人"],
  ]) {
    await fresh();
    await compose(pre, fin);
    const r = await check((patched ? "" : pre[0]) + fin);
    console.log(name, r.doc, r.starts, "composition(s)");
    assert.equal(r.starts, patched ? 1 : 2);
  }
  await fresh("");
  await compose(["能", "你", "你好"], "你好");
  await check("你好");
  await fresh();
  await key("Tab", 9);
  await check(suggestion);
  console.log("Tab OK");
  await fresh();
  await key("ArrowRight", 39);
  await check(suggestion);
  await fresh();
  await put("ASCII test");
  await check("ASCII test");
  await fresh();
  await key("Process", 229);
  await sleep(60);
  await compose(["能", "你", "你好"], "你好");
  await check(patched ? "你好" : "能你好");
  if (!patched) return;
  await fresh();
  await ime("能");
  await sleep(45);
  assert.equal((await state()).dom.includes("data-cumberbatch"), false);
  await ime("");
  await sleep(120);
  let cancel = await check("");
  assert.equal(cancel.pred, suggestion);
  assert.ok(cancel.dom.includes("data-cumberbatch"));
  await key("Tab", 9);
  await check(suggestion);
  console.log("cancel → Tab OK");
  await fresh();
  await compose(["能", "你", "你好"], "你好");
  await compose(["世", "世界"], "世界");
  await check("你好世界");
  console.log("second composition OK");
  await fresh();
  await ime("能");
  await sleep(35);
  await key("Tab", 9);
  assert.notEqual((await state()).doc, suggestion);
  await fresh();
  await compose(["能", "你", "你好"], "你好");
  await check("你好");
  await key("Backspace", 8);
  await sleep(50);
  await key("Backspace", 8);
  await sleep(50);
  assert.equal((await state()).doc, "");
  console.log("editing, repeat, delayed start, no prediction, ASCII OK");
}
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME || "/usr/bin/google-chrome",
    headless: true,
    chromiumSandbox: true,
  });
  try {
    await test(browser);
  } finally {
    await browser.close();
  }
})().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
