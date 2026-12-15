import { createHash, randomUUID } from "node:crypto";
import { once } from "node:events";
import { createServer } from "node:http";
import { resolve } from "node:path";
import { setTimeout } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const service = "catalogo-piloto";
const environment = "homologacao";
const series = new Set([
  "error_ratio", "latency_p95_ms", "requests_per_minute", "saturation_ratio", "observed_at_seconds",
]);

function localPrometheus() {
  let sample;
  const server = createServer((request, response) => {
    const url = new URL(request.url, "http://127.0.0.1");
    const query = url.searchParams.get("query") ?? "";
    const name = query.match(/^sentinela_service_(\w+)\{environment="homologacao"\}$/)?.[1];
    if (!sample || url.pathname !== "/api/v1/query" || !series.has(name)) {
      response.writeHead(404).end();
      return;
    }
    response.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify({
      status: "success",
      data: { resultType: "vector", result: [{
        metric: { service, environment }, value: [sample.observed_at_seconds, String(sample[name])],
      }] },
    }));
  });
  return { server, set(p95) {
    sample = {
      latency_p95_ms: p95, requests_per_minute: 60, error_ratio: 0.005,
      saturation_ratio: 0.3, observed_at_seconds: Date.now() / 1000,
    };
  } };
}

function simulatedDeployment(runId) {
  const digest = createHash("sha256").update(`catalogo-piloto:${runId}`).digest("hex");
  return {
    protocol: "sentinela-sdlc/v1", type: "deployment.completed",
    id: `deployment.completed:${runId}:simulacao`, at: new Date().toISOString(),
    caseId: runId, repository: "piloto/catalogo", proposalHash: digest,
    commitSha: digest.slice(0, 40), issueNumber: 1, pullRequestNumber: 1,
    service, environment, deploymentId: `simulado-${runId.slice(0, 8)}`, artifactDigest: `sha256:${digest}`,
  };
}

async function run() {
  const [runId, scenario = "degradar"] = process.argv.slice(2);
  const secret = process.env.SENTINELA_TOKEN;
  const operator = process.env.OPERATOR_TOKEN;
  const sentinela = process.env.SENTINELA_DIR;
  if (!/^[a-f0-9-]{36}$/.test(runId ?? "") || !["degradar", "recuperar"].includes(scenario)
    || !sentinela || !secret || secret.length < 32 || !operator || operator.length < 32) {
    throw new Error("Defina SENTINELA_DIR e os tokens do .env. Use ID_DO_PILOTO seguido de degradar ou recuperar.");
  }
  const api = new URL("http://127.0.0.1:" + Number(process.env.WEB_PORT ?? 13003));
  const endpoint = `/api/runs/${runId}`;
  async function call(path, body) {
    const response = await fetch(new URL(path, api), {
      method: body ? "POST" : "GET", redirect: "error", signal: AbortSignal.timeout(10_000),
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${body ? secret : operator}`,
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!response.ok) throw new Error(`Operação Assistida HTTP ${response.status}: ${await response.text()}`);
    return response.json();
  }
  const current = await call(endpoint);
  if (current.flow !== "assisted-ops") throw new Error("Selecione uma execução da Operação assistida.");
  if (scenario === "recuperar" && (!current.deployment || current.pending)) {
    throw new Error("Complete a revisão do pré-alerta antes de simular a recuperação.");
  }
  if (scenario === "degradar" && current.deployment) {
    throw new Error("Inicie uma nova execução para simular outro deploy.");
  }

  const mock = localPrometheus();
  mock.server.listen(0, "127.0.0.1");
  await once(mock.server, "listening");
  const path = resolve(sentinela);
  process.chdir(path);
  const moduleURL = (file) => pathToFileURL(resolve(path, file)).href;
  // Configure before importing Sentinela, whose config is initialized on import.
  Object.assign(process.env, {
    DATABASE_URL: `postgresql://sentinela:sentinela_local@127.0.0.1:${Number(process.env.SENTINELA_DB_PORT ?? 56473)}/sentinela`,
    PROMETHEUS_URL: `http://127.0.0.1:${mock.server.address().port}`,
    MONITORED_SERVICES: service, MONITORED_ENVIRONMENT: environment, AI_MODE: "rules",
  });

  let pool;
  try {
    const db = await import(moduleURL("lib/db.ts"));
    pool = db.pool;
    const { samplePrometheus } = await import(moduleURL("worker/prometheus.ts"));
    const { validateEvent } = await import(moduleURL("contracts/sdlc-v1.mjs"));
    await db.migrate();
    const send = (event) => call(`${endpoint}/events`, event);
    let metadata = current.deployment;
    if (scenario === "degradar") {
      const deploy = validateEvent(simulatedDeployment(runId));
      metadata = {
        service: deploy.service, environment: deploy.environment,
        deployment_id: deploy.deploymentId, artifact_digest: deploy.artifactDigest,
      };
      const event = { ...metadata, type: deploy.type, event_id: deploy.id, at: deploy.at, commit_sha: deploy.commitSha };
      await send(event);
      const replay = await send(event);
      if (!replay.duplicate) throw new Error("A reentrega do deploy deveria ser reconhecida como duplicata.");
      console.log(`Deploy simulado recebido e reentrega deduplicada: ${metadata.deployment_id}`);
    }
    const { deployment_id, artifact_digest } = metadata;
    const windows = scenario === "degradar" ? [250, 410, 420] : [260, 250];
    for (const p95 of windows) {
      await setTimeout(250);
      mock.set(p95);
      const [sample] = await samplePrometheus();
      if (!sample || sample.source !== "prometheus" || sample.service !== service || sample.environment !== environment) {
        throw new Error("O Sentinela não produziu uma amostra do serviço de homologação.");
      }
      const event = {
        type: "latency.observed", event_id: randomUUID(), deployment_id, artifact_digest,
        service, environment, at: sample.at, p95_ms: sample.p95, requests_per_minute: sample.rpm,
      };
      await send(event);
      const replay = await send(event);
      if (!replay.duplicate) throw new Error("A reentrega da janela deveria ser reconhecida como duplicata.");
      console.log(`Sentinela → Temporal: p95 ${sample.p95} ms, ${sample.rpm} req/min, reentrega deduplicada`);
    }
  } finally {
    mock.server.closeAllConnections();
    await Promise.all([pool?.end(), new Promise((done) => mock.server.close(done))]);
  }
}

run().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
