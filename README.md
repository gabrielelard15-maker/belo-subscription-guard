# Guardia de Suscripciones y Cobros Raros en Tarjeta — Belo (Hackathon 30x)

> **Demo en vivo 24/7 (Render):** https://belo-subscription-guard.onrender.com  
> **Swagger UI / API Docs:** https://belo-subscription-guard.onrender.com/docs  
> **Video Pitch (ES):** [demo_belo_guard_pitch.mp4](https://github.com/gabrielelard15-maker/belo-subscription-guard/blob/main/demo_belo_guard_pitch.mp4)

Aplicación full-stack (**FastAPI + Pydantic v2 + SQLite WAL + React/Vite/TypeScript**) diseñada para el reto **Banca Agéntica de Belo**. Implementa una **arquitectura de 3 capas**:

1. **Capa 1 — Filtro Determinista (`0` tokens LLM, `< 10 ms`):** `AUTO_APPROVED`, `BLOCKED_CARD_FROZEN` y `FROZEN_CARD` crítico se resuelven en código puro sin invocar al LLM.
2. **Capa 2 — Agente LLM Investigador de SOLO LECTURA (`PENDING_REVIEW`):** ante cobros ambiguos, el LLM (`gemini-3.5-flash-lite`, OpenAI, Anthropic u Ollama, con fallback determinista) ejecuta un bucle acotado de *tool-calling* (máx. 4 pasos) sobre 4 herramientas de solo lectura (`buscar_en_diccionario`, `consultar_precio_belo_fx`, `verificar_web_oficial`, `leer_ultimos_movimientos`).
3. **Capa 3 — Frontera Determinista de Ejecución y Control Humano:** el agente jamás tiene herramientas de escritura; toda aprobación, actualización de regla, expiración `EXPIRED` o congelamiento/reactivación (`b2b.belo.app/mcp`) ocurre exclusivamente por `StateMachine` y confirmación explícita del usuario.

---

## Principios de Arquitectura (No Negociables)

1. **Separación estricta de responsabilidades:** El LLM **NUNCA** toma decisiones financieras, nunca aprueba/rechaza cobros ni congela tarjetas. Solo clasifica contexto ambiguo, resume texto oficial verificado y redacta explicaciones humanas claras en JSON estricto (`LLMAnalystOutput`). Toda ejecución, bloqueo, congelamiento y transición ocurre en código 100% determinista (`RulesEngine` + `StateMachine`).
2. **Aislamiento total por usuario (`user_merchant_book`):** Cada usuario posee su propio diccionario privado de comercios con llave primaria compuesta `(user_id, merchant_key)`. Prohibidas las listas compartidas globales para prevenir envenenamiento de datos entre usuarios.
3. **Cero datos reales:** Todos los usuarios, tarjetas, eventos y comercios semilla son sintéticos (`usr_demo_01`, `card_demo_01`) y sin llaves hardcodeadas.
4. **Integración Belo + Twin Stablecoins (`Decimal` 18 decimales):** Consulta en tiempo real `https://api.belo.app/public/price` (con caché TTL y fallback determinista offline), soportando `PEN`, `USD`, `ARS`, `USDT`, `EUR` y Twin Stablecoins (`PERt`, `ARGt`) usando `Decimal` exclusivamente (nunca `float`).

---

## Arquitectura Híbrida y Flujo de Decisión

```mermaid
flowchart TD
    A["POST /api/v1/webhooks/charge<br/>(CardChargeEvent)"] --> B["BeloAdapter<br/>Normalización multimoneda Decimal 18d<br/>(api.belo.app/public/price + caché)"]
    B --> C["MerchantBookService<br/>Consulta privada aislada por user_id"]
    C --> D{"RulesEngine<br/>(100% Determinista)"}

    D -->|"card_status == FROZEN"| E["BLOCKED_CARD_FROZEN<br/>Flag: CARD_CURRENTLY_FROZEN"]
    D -->|"Todas las reglas OK"| F["AUTO_APPROVED<br/>Autoriza cargo y actualiza fecha"]
    D -->|"RISK_CRITICAL<br/>(Desconocido > umbral o salto > 200%)"| G["FROZEN_CARD<br/>Congela tarjeta en BeloAdapter"]
    D -->|"Anomalía no crítica<br/>(Subida precio / región / desconocido moderado)"| H["PENDING_REVIEW<br/>expires_at = created_at + TTL"]

    F --> I["WebVerifierService<br/>Usa diccionario privado (<30d, sin red)"]
    G --> J["WebVerifierService<br/>Dominios candidatos + Anti-SSRF + Sanitizador"]
    H --> J

    I --> K["LLMAnalystService<br/>Structured Outputs (solo explicación)"]
    J --> K
    E --> K

    K --> L["GuardDecisionPayload + SQLite + Audit Log"]

    H -->|"POST /decisions/{id}/act<br/>antes de expires_at"| M{"Acción Humana"}
    M -->|"APPROVE_ONCE"| N["APPROVED_BY_USER"]
    M -->|"APPROVE_AND_UPDATE_RULE"| O["APPROVED_BY_USER<br/>Actualiza regla privada (+15% tope)"]
    M -->|"REJECT_CHARGE"| P["REJECTED_BY_USER<br/>Tarjeta sigue ACTIVE"]
    M -->|"FREEZE_CARD"| Q["FROZEN_CARD<br/>Congela tarjeta"]

    H -->|"Worker cada 5s / now > expires_at"| R["EXPIRED<br/>Nunca se aprueba por silencio"]
```

---

## Estructura del Proyecto

```text
.
├── app/
│   ├── config.py                    # Configuración vía variables de entorno (.env)
│   ├── main.py                      # Endpoints FastAPI, CORS, lifespan y worker de expiración (5s)
│   ├── models/
│   │   └── schemas.py               # Contratos Pydantic v2 estrictos + serialización Decimal/UTC
│   ├── storage/
│   │   └── database.py              # Persistencia SQLite WAL atómica + tabla de auditoría
│   ├── core/
│   │   ├── state_machine.py         # Máquina de estados finitos (transiciones y TTL/expiración)
│   │   ├── rules_engine.py          # Motor determinista de reglas financieras
│   │   └── pipeline.py              # Orquestador del flujo determinista + IA acotada
│   ├── services/
│   │   ├── merchant_book.py         # CRUD aislado por user_id para user_merchant_book
│   │   ├── belo_adapter.py          # Cliente api.belo.app/public/price + simulador tarjeta Belo
│   │   ├── web_verifier.py          # Normalización, dominio oficial, anti-SSRF y anti-prompt-injection
│   │   └── llm_analyst.py           # Structured outputs (OpenAI / Anthropic / Ollama + fallback offline)
│   └── seed/
│       └── demo_scenarios.py        # Dataset sintético y ejecutor de los 4 escenarios end-to-end
├── tests/
│   └── test_end_to_end.py           # Suite pytest (estados, expiraciones, aislamiento, SSRF, Decimal)
├── frontend/
│   ├── src/
│   │   ├── App.tsx                  # Dashboard principal con polling en vivo cada 2s
│   │   ├── lib/api.ts               # Cliente HTTP tipado (VITE_API_BASE_URL o mismo origen)
│   │   ├── lib/format.ts            # Formateadores tabulares, estilos de estado y countdown TTL
│   │   ├── types/api.ts             # Contratos TypeScript espejo de Pydantic v2
│   │   └── components/              # TopBarConsole, CustomChargeForm, VirtualCardPanel, MerchantBookPanel, DecisionFeed, DecisionCard
│   ├── .env.example
│   ├── package.json
│   └── vite.config.ts
├── .env.example
├── pyproject.toml
├── requirements.txt
└── README.md
```

---

## Seguridad en la Verificación Web (`web_verifier.py`)

1. **Diccionario privado primero:** Si el comercio está en `user_merchant_book` del usuario, fue verificado hace menos de 30 días y no presenta anomalía de monto/región, responde directamente sin hacer llamadas externas.
2. **Validación dura de hostname (anti-SSRF):** Parseo con `urllib.parse.urlparse`, exigencia de `https`, rechazo de credenciales embebidas, puertos no estándar, `localhost`, IPs privadas/loopback/metadata (`ipaddress`), verificación DNS de IP global y verificación estricta de propiedad del dominio raíz (bloquea `netflix.com.evil.com`).
3. **Protección contra redirecciones externas:** Las peticiones usan `follow_redirects=False` y validan cada salto `3xx` contra la lista de dominios oficiales permitidos (máx. 3 saltos).
4. **Sanitización anti-prompt-injection:** Elimina scripts/estilos/HTML/caracteres invisibles, neutraliza etiquetas de escape, trunca a 2,500 caracteres y envuelve el contenido dentro de `<untrusted_official_web_data>...</untrusted_official_web_data>`.

---

## Instalación y Ejecución

### 1. Instalar dependencias

```bash
pip install -r requirements.txt
```

### 2. (Opcional) Configurar variables de entorno

Copia `.env.example` a `.env`. **No necesitas ninguna API key** para correr la demo completa ni los tests: por defecto usa `BELO_PRICE_MODE=live` (con fallback automático si no hay internet), `WEB_VERIFIER_MODE=hybrid` y `LLM_PROVIDER=auto` (con fallback determinista offline).

```bash
cp .env.example .env
```

### 3. Levantar en Desarrollo (Backend + Frontend por separado)

**Terminal 1 — Backend FastAPI:**
```bash
uvicorn app.main:app --reload
```

**Terminal 2 — Frontend React + Vite:**
```bash
cd frontend
cp .env.example .env   # Opcional: por defecto apunta a http://localhost:8000
npm install
npm run dev
```

- Dashboard Frontend (desarrollo): `http://localhost:5173`
- Documentación interactiva Swagger UI: `http://127.0.0.1:8000/docs`
- Healthcheck: `http://127.0.0.1:8000/health`
- Precios de referencia Belo / Twin: `http://127.0.0.1:8000/api/v1/prices`

### 4. Despliegue Unificado en un Solo Link Público (FastAPI sirviendo `frontend/dist`)

Para desplegar backend + frontend juntos sin problemas de CORS:

```bash
cd frontend
npm install
npm run build
cd ..
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Cuando existe `frontend/dist/index.html`, FastAPI sirve automáticamente el Dashboard en `/` y sus assets en `/assets/*`, manteniendo intactos `/api/v1/*`, `/health` y `/docs`. En build de producción sin `VITE_API_BASE_URL`, el frontend consume automáticamente el mismo origen (`/api/v1/...`).

#### Deploy con Docker / Render / Railway
El repositorio incluye `Dockerfile` (multi-stage Node + Python), `.dockerignore` y `render.yaml` listos para producción:
```bash
# Probar contenedor localmente
docker build -t belo-guard .
docker run -p 8000:8000 belo-guard
```
En **Render**, selecciona *New → Blueprint* y apunta a este repositorio (`render.yaml` configura automáticamente el build Docker y `/health`). En **Railway**, basta con conectar el repositorio y detectará el `Dockerfile` automáticamente.

### 5. Ejecutar pruebas automatizadas

```bash
pytest -v
```

---

## Endpoints Principales

| Método | Ruta | Descripción |
| :--- | :--- | :--- |
| `POST` | `/api/v1/webhooks/charge` | Recibe `CardChargeEvent`, ejecuta el pipeline completo y devuelve `GuardDecisionPayload`. |
| `POST` | `/api/v1/decisions/{event_id}/act` | Ejecuta acción humana (`APPROVE_ONCE`, `APPROVE_AND_UPDATE_RULE`, `REJECT_CHARGE`, `FREEZE_CARD`) validando expiración y aislamiento. |
| `POST` | `/api/v1/maintenance/expire-pending` | Fuerza la evaluación de expiraciones pendientes (adicional al worker automático cada 5s). |
| `POST` | `/api/v1/cards/{card_id}/unfreeze` | Reactiva explícitamente una tarjeta congelada (`FROZEN -> ACTIVE`). |
| `GET` | `/api/v1/users/{user_id}/dashboard` | Devuelve tarjetas, historial de decisiones, diccionario privado, auditoría y métricas de ahorro/bloqueo. |
| `GET` | `/api/v1/belo/mcp-status` | Estado del conector Belo B2B MCP (`https://b2b.belo.app/mcp`), metadata OAuth 2.1 (`bifrost.belo.app`) y modo activo (`mcp` o `simulator`). |
| `POST` | `/api/v1/demo/reset` | Reinicia la base sintética con `usr_demo_01` (Spotify S/ 20.90, Netflix S/ 35.90, iCloud+ S/ 12.90). |
| `POST` | `/api/v1/demo/run-scenario/{scenario_id}` | Ejecuta uno de los 4 escenarios end-to-end. |

---

## Guía Rápida de los 4 Escenarios de Demo

```bash
# Reiniciar base sintética
curl -X POST http://127.0.0.1:8000/api/v1/demo/reset

# 1. Cobro recurrente normal (Spotify S/ 20.90 -> AUTO_APPROVED sin salir a internet)
curl -X POST http://127.0.0.1:8000/api/v1/demo/run-scenario/1_normal_recurring

# 2. Subida verificada en sitio oficial (Netflix S/ 49.90 +39% -> PENDING_REVIEW + help.netflix.com)
curl -X POST http://127.0.0.1:8000/api/v1/demo/run-scenario/2_price_hike_verified

# 3. Anomalía crítica en comercio desconocido (CRYPTO*FAST-DRAIN LUX 850 USD -> FROZEN_CARD)
curl -X POST http://127.0.0.1:8000/api/v1/demo/run-scenario/3_unknown_anomaly_freeze

# 4. Expiración automática en 2s (EXPIRED) + cobro legítimo detenido con tarjeta congelada (BLOCKED_CARD_FROZEN)
curl -X POST http://127.0.0.1:8000/api/v1/demo/run-scenario/4_expiration_and_frozen_impact

# Reactivar tarjeta congelada
curl -X POST http://127.0.0.1:8000/api/v1/cards/card_demo_01/unfreeze

# Consultar dashboard de usuario
curl http://127.0.0.1:8000/api/v1/users/usr_demo_01/dashboard
```
