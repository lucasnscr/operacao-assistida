# Operação Assistida

Agente persistente de acompanhamento de aplicações após o deploy. O piloto conecta [Sentinela](https://github.com/lucasnscr/sentinela), Temporal e Qwen local, com pré-alertas e aprovação humana em um painel web.

O Sentinela valida o contrato SDLC e coleta as amostras do serviço sintético. O Temporal guarda a correlação da versão, a ordem das janelas, a deduplicação dos eventos e a aprovação vinculada à mensagem. Regras avaliam a saúde. O Qwen, via Pydantic AI, escreve uma orientação opcional. O painel gera um comprovante simulado quando o operador aprova o alerta.

## Executar localmente

Tenha Docker Compose, Node 24, um checkout do Sentinela com `npm ci` e, para o modo com IA, Ollama com um modelo Qwen instalado. Confira o nome com `ollama list`.

1. Copie `.env.example` para `.env` e preencha `OPERATOR_TOKEN` e `SENTINELA_TOKEN` com valores diferentes de pelo menos 32 caracteres. Gere cada valor com `openssl rand -hex 32`. Configure `QWEN_MODEL` com o nome instalado ou use demonstração.
2. Suba a aplicação e o PostgreSQL do conector.

   ```bash
   docker compose --profile sentinela up -d --build --wait
   ```

3. Abra o [painel local](http://127.0.0.1:13003), entre com o `OPERATOR_TOKEN`, selecione Qwen ou demonstração e clique em **Iniciar monitoramento**. Copie o **ID do monitor**.
4. No terminal, carregue a configuração e aponte para o checkout do Sentinela. O cenário publica um deploy simulado e três amostras de latência p95 de 250, 410 e 420 ms. O pré-alerta exige duas janelas a partir de 400 ms, com pelo menos 15 requisições por minuto. O limite de incidente é 500 ms.

   ```bash
   set -a
   source .env
   set +a
   export SENTINELA_DIR=/caminho/para/sentinela
   export RUN_ID=cole-o-id-do-monitor
   "$SENTINELA_DIR/node_modules/.bin/tsx" scripts/sentinela.mjs "$RUN_ID" degradar
   ```

5. Com o alerta pendente, rode `docker compose restart worker` e recarregue o painel. Revise e aprove a mesma mensagem. O painel registra um comprovante.
6. Envie duas amostras saudáveis e confira **Recuperado**.

   ```bash
   "$SENTINELA_DIR/node_modules/.bin/tsx" scripts/sentinela.mjs "$RUN_ID" recuperar
   ```

A [interface do Temporal](http://127.0.0.1:8236) mostra os workflows `AssistedOpsV1`. Use `docker compose --profile sentinela down` para parar o ambiente e preservar os volumes.

## Testes

O teste Python verifica a política, as proteções contra evidências antigas ou divergentes e o alerta padrão quando a inferência falha. O teste de navegador usa o stack ativo, o coletor do Sentinela e o Qwen real. Ele confirma que a mesma aprovação volta após reiniciar o worker, que há um único comprovante e que o monitor registra a recuperação.

```bash
uv run --locked pytest -q
npm ci
npx playwright install chromium
SENTINELA_DIR=/caminho/para/sentinela npm run test:e2e
```

## Escopo

O piloto usa um operador local, um deploy por monitor e até 100 eventos. Deploy, amostras Prometheus e entrega do aviso são simulados. A coleta e a validação do Sentinela, o armazenamento, a inferência no modo Qwen e a persistência do Temporal são executados de verdade. Os tokens ficam no ambiente local. Os serviços do Compose são publicados em loopback.
