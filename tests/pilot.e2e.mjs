import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { resolve } from "node:path";
import { test } from "node:test";
import { promisify } from "node:util";
import { chromium } from "playwright";

const exec = promisify(execFile);

test("Qwen, aprovação persistente e recuperação no painel", { timeout: 260_000 }, async () => {
  const { SENTINELA_DIR, OPERATOR_TOKEN, WEB_PORT = "13003", QWEN_MODEL } = process.env;
  assert.ok(SENTINELA_DIR && OPERATOR_TOKEN && QWEN_MODEL);
  const address = "http://127.0.0.1:" + WEB_PORT;
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    await page.goto(address);
    await page.getByLabel("Token do operador").fill(OPERATOR_TOKEN);
    await page.getByRole("button", { name: "Conectar" }).click();
    await page.getByLabel("Modo de redação").selectOption("qwen");
    await page.getByRole("button", { name: "Iniciar monitoramento" }).click();
    await page.getByText("Aguardando deploy", { exact: true }).waitFor();
    const run = await page.getByLabel("ID do monitor").inputValue();
    const drive = (phase) => exec(resolve(SENTINELA_DIR, "node_modules/.bin/tsx"),
      ["scripts/sentinela.mjs", run, phase], { timeout: 45_000 });
    const status = async () => {
      const response = await fetch(address + "/api/runs/" + run, {
        headers: { Authorization: "Bearer " + OPERATOR_TOKEN },
      });
      assert.equal(response.status, 200);
      return response.json();
    };
    const { stdout } = await drive("degradar");
    assert.equal(stdout.match(/reentrega deduplicada/g).length, 4);
    await page.getByText("Resumo com Qwen", { exact: true }).waitFor({ timeout: 165_000 });
    const before = await status();
    assert.equal(before.health, "pre_alert");
    assert.equal(before.history.at(-1).draft.model, QWEN_MODEL);
    assert.ok(before.history.at(-1).draft.usage.requests > 0);
    const worker = (await exec("docker", ["compose", "ps", "-q", "worker"])).stdout.trim();
    const startedAt = async () => (await exec("docker", ["inspect", "-f", "{{.State.StartedAt}}", worker])).stdout.trim();
    const started = await startedAt();
    await exec("docker", ["compose", "restart", "worker"], { timeout: 35_000 });
    assert.notEqual(await startedAt(), started);
    await page.reload();
    await page.getByRole("heading", { name: "Alerta para revisão" }).waitFor();
    assert.deepEqual((await status()).pending, before.pending);
    await page.getByRole("button", { name: "Aprovar alerta" }).click();
    await page.getByText(/Comprovante simulado/).waitFor();
    await drive("recuperar");
    await page.getByText("Recuperado", { exact: true }).waitFor();
    const after = await status();
    assert.equal(after.health, "recovered");
    assert.equal(after.history.filter((item) => item.receipt_id).length, 1);
    assert.equal(await page.getByText(/Comprovante simulado/).count(), 1);
  } finally {
    await browser.close();
  }
});
