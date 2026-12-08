"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const { chromium } = require("playwright");
const origin = process.env.COMPANY_PREVIEW_ORIGIN || "http://127.0.0.1:4173";
const screens = process.env.COMPANY_PREVIEW_DIR || "company-preview";
const expectPhone = process.env.COMPANY_EXPECT_PHONE !== "0";
const routes = ["/", "/services", "/categories/curtains", "/services/ustanovka-karniza", "/facades", "/how-it-works", "/business", "/quality", "/careers", "/documents", "/feedback", "/contacts", "/privacy", "/articles/podgotovit-zayavku", "/articles/mokryy-ili-ventiliruemyy-fasad", "/articles/podklyuchenie-tehniki-podgotovka", "/faq"];

function collectErrors(page, errors) {
  page.on("pageerror", error => errors.push(page.url() + ": " + error.message));
  page.on("console", message => {
    if (message.type() === "error") errors.push(page.url() + ": " + message.text());
  });
}

async function checkServices(page) {
  const services = page.locator("#services details");
  assert.equal(await services.count(), 6, "all six household service directions");
  for (const service of await services.all()) {
    const summary = service.locator("summary");
    assert.ok(await summary.isVisible(), "service can be discovered without expanding it");
    await summary.press("Enter");
    assert.equal(await service.getAttribute("open"), "", "Enter expands the service");
    assert.ok(await service.locator('a[href^="/categories/"]').isVisible(), "service has a usable category link");
    assert.ok(await service.locator('a[href^="mailto:home_master92@mail.ru"]').isVisible(), "service has a usable email link");
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "expanded service does not create horizontal overflow");
    await summary.press("Space");
    assert.equal(await service.getAttribute("open"), null, "Space collapses the service");
  }
}

async function checkMobileMenu(page) {
  const menu = page.locator("header details");
  const summary = menu.locator("summary");
  assert.ok(await summary.isVisible(), "mobile menu is accessible");
  await summary.press("Enter");
  assert.equal(await menu.getAttribute("open"), "", "keyboard opens mobile menu");
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "open mobile menu does not create horizontal overflow");
  await page.keyboard.press("Escape");
  assert.equal(await menu.getAttribute("open"), null, "Escape closes mobile menu");
  await summary.press("Space");
  await menu.locator('a[href="#works"], a[href="/#works"]').click();
  await page.waitForURL(url => url.hash === "#works");
  assert.equal(await menu.getAttribute("open"), null, "choosing a page section closes mobile menu");
}

(async () => {
  await fs.mkdir(screens, {recursive: true});
  const browser = await chromium.launch({headless: true, executablePath: process.env.COMPANY_BROWSER_PATH || undefined});
  try {
    for (const route of ["/order", "/request?kind=business", "/login"]) {
      const res = await fetch(origin + route, {redirect:"manual"});
      assert.equal(res.status, 307, route + " must redirect");
      assert.equal(new URL(res.headers.get("location"), origin).pathname, "/contacts");
    }
    const proposal = await fetch(origin + "/company-proposal.pdf");
    assert.equal(proposal.status, 200);
    assert.ok(Buffer.from(await proposal.arrayBuffer()).subarray(0,5).toString() === "%PDF-", "proposal PDF");
    for (const width of [1440, 768, 390, 360]) {
      const page = await browser.newPage({viewport: {width, height: 900}, deviceScaleFactor: 1});
      page.setDefaultTimeout(15000);
      const errors = [];
      collectErrors(page, errors);
      for (const route of routes) {
        const res = await page.goto(origin + route, {waitUntil: "networkidle"});
        assert.equal(res.status(), 200, route);
        assert.equal(await page.locator("h1").count(), 1, route + " h1");
        assert.equal(await page.locator("form, input, textarea").count(), 0, route + " intake controls");
        assert.equal(await page.locator('a[href^="/request"], a[href^="/order"], a[href^="/client/"], a[href^="/login"]').count(), 0, route + " no booking or personal account links");
        assert.equal(await page.getByRole("link", {name:/Личный кабинет|Войти/}).count(), 0, route + " no personal account CTA");
        if (expectPhone) {
          assert.ok(await page.locator('footer a[href="tel:+79816849719"]').count(), route + " optional telephone in footer");
        } else {
          assert.equal(await page.locator('a[href^="tel:"]').count(), 0, route + " no telephone links");
          const html = await page.content();
          assert.ok(!html.includes("684-97-19") && !html.includes("79816849719"), route + " no phone in HTML or metadata");
          assert.equal(await page.getByRole("link", {name:/Позвонить/}).count(), 0, route + " no call CTA");
        }
        assert.ok(await page.locator('a[href="mailto:home_master92@mail.ru"]').count(), route + " mail");
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), width + "px overflow: " + route);
        await page.evaluate(async () => {
          const photos = [...document.querySelectorAll("img")];
          for (const img of photos) img.loading = "eager";
          await Promise.all(photos.map(img => img.decode().catch(() => {})));
        });
        assert.ok(await page.locator("img").evaluateAll(imgs => imgs.every(img => img.naturalWidth > 0)), route + " broken image");
        if (route === "/" || route === "/business") {
          const text = await page.locator("main").innerText();
          assert.match(text, /Лемана\s+Про/i, route + " partner");
          assert.match(text, /Петрович/, route + " partner");
        }
        if (route === "/facades") {
          for (const heading of ["Мокрый фасад", "Вентилируемый фасад", "Утепление фасадов"])
            assert.equal(await page.getByRole("heading", {name:heading,exact:true}).count(), 1);
        }
        if (route === "/") {
          await checkServices(page);
          assert.equal(await page.locator("#works img").count(), 2, "approved two-photo portfolio");
          assert.match(await page.locator("#works").innerText(), /иллюстраци/i, "illustrations are not presented as verified portfolio photographs");
          const facades = page.getByRole("region", {name:"Отделка и утепление фасадов"});
          const disclosure = facades.locator("details");
          if (await disclosure.count()) {
            await disclosure.locator("summary").press("Enter");
            assert.ok(await facades.locator('a[href="/facades"]').isVisible(), "facade details lead to the full service page");
            await disclosure.locator("summary").press("Space");
          } else {
            assert.ok(await facades.locator('a[href="/facades"]').isVisible(), "facades lead to the full service page");
          }
          if (width <= 768) await checkMobileMenu(page);
        }
        const capture = (route === "/" && (width === 1440 || width === 390)) || (route === "/facades" && width === 390);
        if (capture) {
          await page.evaluate(async () => {
            await document.fonts.ready;
            window.scrollTo({top:0, behavior:"instant"});
          });
          await page.screenshot({path: screens + "/" + (route === "/" ? "home" : "facades") + "-" + width + ".png", fullPage: true, animations: "disabled"});
        }
      }
      assert.deepEqual(errors, [], width + "px client errors");
      await page.close();
    }

    const reduced = await browser.newPage({viewport:{width:390,height:844},reducedMotion:"reduce"});
    const reducedErrors = [];
    collectErrors(reduced, reducedErrors);
    await reduced.goto(origin + "/", {waitUntil:"domcontentloaded"});
    const runningAnimations = () => document.getAnimations().filter(animation =>
      (animation.playState === "running" || animation.pending) && animation.effect?.getComputedTiming().activeDuration > 0
    ).map(animation => ({state:animation.playState, duration:animation.effect.getComputedTiming().activeDuration}));
    assert.deepEqual(await reduced.evaluate(runningAnimations), [], "reduced motion has no ongoing nonzero-duration animations");
    assert.equal(await reduced.locator('.hm-intro-motion, [data-site-loader], [role="progressbar"]').count(), 0, "no introductory loader");
    const heroImage = reduced.locator("main img").first();
    await heroImage.evaluate(img => img.decode());
    await reduced.evaluate(() => document.fonts.ready);
    const heroPosition = img => ({top:img.getBoundingClientRect().top + window.scrollY, transform:getComputedStyle(img).transform});
    const before = await heroImage.evaluate(heroPosition);
    await reduced.evaluate(async () => {
      window.scrollTo({top:200, behavior:"instant"});
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    });
    const after = await heroImage.evaluate(heroPosition);
    assert.ok(Math.abs(after.top - before.top) <= 1, "hero remains in the same document position while scrolling");
    assert.equal(after.transform, before.transform, "hero has no scroll-driven transform");
    await reduced.locator("#services summary").first().press("Enter");
    assert.deepEqual(await reduced.evaluate(runningAnimations), [], "reduced motion also applies when opening a service");
    assert.deepEqual(reducedErrors, [], "reduced-motion client errors");
    await reduced.close();

    const noJs = await browser.newPage({viewport:{width:390,height:844},javaScriptEnabled:false});
    await noJs.goto(origin + "/", {waitUntil:"networkidle"});
    const service = noJs.locator("#services details").first();
    await service.locator("summary").press("Enter");
    assert.equal(await service.getAttribute("open"), "", "service information works without JavaScript");
    const category = service.locator('a[href^="/categories/"]');
    const categoryPath = await category.getAttribute("href");
    assert.ok(await category.isVisible(), "category link is visible without JavaScript");
    await noJs.keyboard.press("Tab");
    assert.ok(await category.evaluate(link => document.activeElement === link), "Tab reaches the category link from its summary");
    await Promise.all([
      noJs.waitForURL(origin + categoryPath),
      noJs.keyboard.press("Enter"),
    ]);
    assert.equal(await noJs.locator("h1").count(), 1, "category navigation works without JavaScript");
    await noJs.goto(origin + "/", {waitUntil:"networkidle"});
    const menu = noJs.locator("header details");
    await menu.locator("summary").press("Enter");
    assert.equal(await menu.getAttribute("open"), "", "native menu works without JavaScript");
    const facadeLink = menu.locator('a[href="/facades"]');
    assert.ok(await facadeLink.isVisible(), "mobile menu link is visible without JavaScript");
    await facadeLink.focus();
    assert.ok(await facadeLink.evaluate(link => document.activeElement === link), "mobile menu link receives keyboard focus");
    await Promise.all([
      noJs.waitForURL(origin + "/facades"),
      noJs.keyboard.press("Enter"),
    ]);
    assert.equal(await noJs.locator("h1").count(), 1, "menu navigation works without JavaScript");
    await noJs.close();
    console.log("Information site: routes, images, PDF, service disclosures, mobile menu, responsive layout, reduced motion and navigation without JavaScript passed.");
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode=1;});
