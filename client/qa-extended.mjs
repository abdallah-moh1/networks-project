import { chromium } from "playwright";
import assert from "node:assert/strict";

const BASE = "http://localhost:8000";
const browser = await chromium.launch({ headless: true });
const stamp = Date.now().toString(36);
const userA = `qa_a_${stamp}`;
const userB = `qa_b_${stamp}`;
const password = "TestPassword123!";
let passed = 0;
let failed = 0;

async function test(name, fn) {
  try {
    await fn();
    passed++;
    console.log("PASS:", name);
  } catch (e) {
    failed++;
    console.log("FAIL:", name, e.message);
    throw e;
  }
}

async function signup(page, username) {
  await page.goto(BASE + "/signup");
  await page.locator('input[name="first_name"]').fill("QA");
  await page.locator('input[name="last_name"]').fill(username);
  await page.locator('input[name="username"]').fill(username);
  await page.locator('input[name="password"]').fill(password);
  await page.locator('input[name="confirm"]').fill(password);
  await page.getByRole("button", {
    name: "Sign Up", exact: true
  }).click();
  await page.waitForURL("**/chats", { timeout: 30000 });
}

async function login(page, username) {
  await page.goto(BASE + "/login");
  await page.locator('input[name="username"]').fill(username);
  await page.locator('input[name="password"]').fill(password);
  await page.getByRole("button", {
    name: /log in|login|sign in/i
  }).click();
  await page.waitForURL("**/chats", { timeout: 30000 });
}

async function openChat(page, username) {
  await page.goto(BASE + "/chats/" + username);
  await page.waitForFunction(() => {
    const input = document.querySelector(".thread-composer textarea");
    return input && !input.disabled;
  }, { timeout: 15000 });
}

async function send(page, text) {
  await page.locator(".thread-composer textarea").fill(text);
  await page.getByRole("button", {
    name: "Send", exact: true
  }).click();
}

async function receive(page, text) {
  await page.locator(".bubble").getByText(text, {
    exact: true
  }).first().waitFor({ timeout: 20000 });
}

async function mode(page, value) {
  await page.goto(BASE + "/chats");
  await page.getByLabel("Messaging protocol").selectOption(value);
  await page.waitForFunction(
    value => sessionStorage.getItem("chat_protocol") === value,
    value
  );
  await page.waitForTimeout(1500);
}

const contextA = await browser.newContext();
const contextB = await browser.newContext();
const a = await contextA.newPage();
const b = await contextB.newPage();

let httpRequests = 0;
let newSockets = 0;
let monitorHttp = false;

for (const page of [a, b]) {
  page.on("request", req => {
    if (req.url().includes("/api/messages/")) httpRequests++;
  });
  page.on("websocket", () => {
    if (monitorHttp) newSockets++;
  });
}

try {
  await test("Register first account", async () => {
    await signup(a, userA);
  });

  await test("Register second account", async () => {
    await signup(b, userB);
  });

  await test("Open encrypted conversations", async () => {
    await openChat(a, userB);
    await openChat(b, userA);
  });

  await test("WebSocket message A to B", async () => {
    await send(a, "WebSocket test message");
    await receive(b, "WebSocket test message");
  });

  await test("WebSocket seen receipt", async () => {
    await a.locator(".bubble-status.seen").last()
      .waitFor({ timeout: 15000 });
  });

  await test("Switch both accounts to HTTP", async () => {
    await mode(a, "http");
    await mode(b, "http");

    newSockets = 0;
    httpRequests = 0;
    monitorHttp = true;

    await openChat(a, userB);
    await openChat(b, userA);
  });

  await test("HTTP message A to B", async () => {
    await send(a, "HTTP test message");
    await receive(b, "HTTP test message");
  });

  await test("HTTP seen receipt", async () => {
    await a.locator(".bubble-status.seen").last()
      .waitFor({ timeout: 20000 });
  });

  await test("HTTP message B to A", async () => {
    await send(b, "HTTP reply");
    await receive(a, "HTTP reply");
  });

  await test("HTTP operates without opening WebSockets", async () => {
    assert.ok(httpRequests > 0);
    assert.equal(newSockets, 0);
  });

  await test("No duplicate HTTP messages", async () => {
    await a.waitForTimeout(2500);
    assert.equal(
      await b.getByText("HTTP test message", {
        exact: true
      }).count(), 1
    );
  });

  await test("HTTP history survives refresh", async () => {
    await a.reload();
    await receive(a, "HTTP reply");
    await receive(a, "WebSocket test message");
  });

  monitorHttp = false;

  await test("Mixed HTTP and WebSocket communication", async () => {
    await mode(b, "ws");
    await openChat(b, userA);

    await send(a, "HTTP to WebSocket");
    await receive(b, "HTTP to WebSocket");

    await send(b, "WebSocket to HTTP");
    await receive(a, "WebSocket to HTTP");
  });

  await test("Recover encrypted history on second device", async () => {
    const contextC = await browser.newContext();
    try {
      const c = await contextC.newPage();
      await login(c, userA);
      await openChat(c, userB);
      await receive(c, "WebSocket test message");
      await receive(c, "HTTP test message");
    } finally {
      await contextC.close();
    }
  });


  await test("Offline HTTP message recovery", async () => {
    await contextA.setOffline(true);

    try {
      await send(a, "Offline recovery test");
      await a.waitForTimeout(2500);
    } finally {
      await contextA.setOffline(false);
    }

    await receive(b, "Offline recovery test");
  });

  await test("No duplicate after reconnect", async () => {
    await b.waitForTimeout(3000);
    assert.equal(
      await b.getByText("Offline recovery test", {
        exact: true
      }).count(), 1
    );
  });

  await test("Same-account WebSocket session replacement", async () => {
    const contextD = await browser.newContext();

    let reconnects = 0;
    const countSocket = () => reconnects++;
    b.on("websocket", countSocket);

    try {
      const d = await contextD.newPage();
      await login(d, userB);
      await openChat(d, userA);

      await d.waitForTimeout(7000);

      assert.equal(reconnects, 0,
        "Old device attempted to reconnect");

      await send(d, "Replacement session works");
      await receive(a, "Replacement session works");

      await d.waitForTimeout(2500);
      assert.equal(reconnects, 0);

    } finally {
      b.off("websocket", countSocket);
      await contextD.close();
    }
  });

} catch {
  await a.screenshot({ path: "qa-a.png" }).catch(() => {});
  await b.screenshot({ path: "qa-b.png" }).catch(() => {});
} finally {
  console.log("-------------------------");
  console.log("Passed:", passed);
  console.log("Failed:", failed);
  await browser.close();
  process.exitCode = failed ? 1 : 0;
}
