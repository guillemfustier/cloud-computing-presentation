# simcloud-auth (solución A: integración con el orquestador)

**Copia de `../simcloud-auth` con la integración con el orquestador del
servidor (90-SERVER, rama `develop-server` del repo del seminario).** El
original queda intacto; el `git diff` de esta carpeta muestra exactamente los
cambios de la solución A.

Reparto acordado (README de 90-SERVER): **simcloud-auth posee usuarios,
login y multi-tenancy (JWT); el orquestador posee contenedores, puertos y
GPU.** La API ya no crea contenedores de sesión: llama a su REST con un
token de servicio y guarda en su BD el `orchestratorId` y los datos de
acceso que él devuelve. Los `/trainings` también: con el orquestador cada
training es un job suyo (`POST /v1/jobs`: un learner y N actores, 93-TRAINING);
con podman/noop siguen siendo contenedores `rl-<id>` locales.

Qué cambia respecto al original:

| Fichero | Cambio |
|---|---|
| `services/OrchestratorLauncher.java` | **Nuevo.** Cliente HTTP del orquestador: `POST /v1/sessions` (contrato openapi.yaml: user_id, environment_id, limits), `DELETE`, `GET` (refresh) y `POST /access-token`. Bearer con `SIM_API_TOKEN`, timeout 30 s. |
| `services/ContainerLauncher.java` | `startSession(session, owner)` (el orquestador necesita el usuario del JWT), `stopSession(session)`, `refreshSession(session)` y `desktopLink(session)` + record `DesktopLink`. |
| `services/PodmanLauncher.java`, `NoopLauncher.java` | Firmas nuevas; `refreshSession` no-op y `desktopLink` null (sin orquestador se entra con url+password). |
| `services/RuntimeLauncher.java` | `simcloud.launcher = podman \| noop \| orchestrator` (sesiones y trainings). |
| `services/OrchestratorLauncher.java`, `TrainingLauncher.java` | Trainings como jobs del orquestador: crear, refrescar (estado, éxito, reward, error), pausar, reanudar, escalar actores, parar, vídeo y modelo. |
| `resources/TrainingResource.java`, `data/Training.java` | Columnas `orchestratorJobId`, `actors`, `successRate`, `error`; `GET /{id}` devuelve el detalle del job (`job`: progreso, curva, resultado); endpoints `DELETE /{id}`, `PATCH /{id}`, `POST /{id}/pause`, `/resume`, `GET /{id}/video`. |
| `data/SimulationSession.java` | Columnas nuevas: `orchestratorId`, `desktopUrl`, `zenohEndpoint`, `zenohUser`, `zenohPassword`, `zenohConfig`. |
| `resources/SessionResource.java` | `GET /{id}` refresca desde el orquestador (como `TrainingResource.refresh`), respuesta con credenciales Zenoh, endpoint nuevo `POST /{id}/desktop-link` (enlace de un solo uso; 409 con podman/noop). |
| `application.properties` | `simcloud.orchestrator.base-url/token/max-duration-minutes/idle-timeout-minutes`; `worlds` = ids de entorno del catálogo (`gazebo-diff-drive`, ..., y los de geoinformática `geo-*`, sin ROS 2: sin datos Zenoh) en modo orchestrator; perfiles dev/test siguen con noop + nombres de la demo. |

Estados de sesión con orquestador (su vocabulario): `pending, queued,
starting, running, stopping, stopped, failed` — se persisten tal cual y el
frontend los puede mostrar directamente.

## Probar la integración en el portátil (modo mock del orquestador)

```bash
# 1. Orquestador mock del repo del seminario (sin GPU; sesiones "running" en 2 s)
cd <repo-del-seminario>/90-SERVER
cp .env.example .env                       # SIM_API_TOKEN=un-token, SIM_BACKEND=mock
docker compose up -d --build orchestrator

# 2. Esta API apuntando a él (token igual que SIM_API_TOKEN)
cd ../simcloud-auth-orchestrator
SIMCLOUD_ORCHESTRATOR_TOKEN=un-token ./mvnw quarkus:dev

# 3. Flujo completo
TOKEN=$(curl -s -X POST http://localhost:8080/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"ana","password":"1234"}' | sed 's/.*"token":"\([^"]*\).*/\1/')
curl -X POST http://localhost:8080/sessions -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"world":"gazebo-diff-drive"}'
curl -X POST http://localhost:8080/sessions/0/desktop-link -H "Authorization: Bearer $TOKEN"
curl http://localhost:8080/sessions/0 -H "Authorization: Bearer $TOKEN"   # refresca status
curl -X DELETE http://localhost:8080/sessions/0 -H "Authorization: Bearer $TOKEN"
```

Tests: 34 (auth 6 + sessions 8 + trainings 10 + orchestrator 10 contra un
stub HTTP del contrato, sin orquestador real). Como en el original:
`TESTCONTAINERS_RYUK_DISABLED=true ./mvnw test` (colima).

---

Microservicio de control de usuarios, sesiones y trainings de SimCloud
(SJK005 Cloud Computing). Sigue el patrón del profesor (ContactListJPA):
**Resource → DAO → Entity**, REST stateless con JWT.

Basado en la investigación de `../proyecto-docs/investigacion-auth-usuarios-sesiones.md`.

## Arquitectura

```
resources/AuthResource.java        → @Path("/auth"): POST /register, POST /login, GET /me
resources/SessionResource.java     → @Path("/sessions"): CRUD de sesiones, filtra por owner
resources/TrainingResource.java   → @Path("/trainings"): lanza/sigue RL, descarga modelo
resources/WorldResource.java       → @Path("/worlds"): tarjetas del dashboard
services/UserDAO{,JPA}.java        → usuarios (BCrypt)
services/SessionDAO{,JPA}.java     → sesiones (FK owner → users.username)
services/TrainingDAO{,JPA}.java   → trainings (id SERIAL, FK owner)
services/ContainerLauncher.java   → interfaz: contenedores selkies-<id>
services/TrainingLauncher.java    → interfaz: contenedores rl-<id>
services/PodmanLauncher.java       → impl. real (servidor: socket podman montado)
services/NoopLauncher.java         → impl. portatil (no crea nada, solo loguea)
services/RuntimeLauncher.java      → elige podman|noop en RUNTIME (simcloud.launcher)
data/User.java                     → @Entity users: username @Id, password BCrypt
data/SimulationSession.java        → @Entity sessions: id, owner, world, puertos, status
data/Training.java                 → @Entity trainings: id SERIAL, algo, env, steps, reward
```

Extensiones Quarkus: `rest-jackson`, `jackson`, `hibernate-orm`, `jdbc-postgresql`,
`smallrye-jwt`, `smallrye-jwt-build`, `elytron-security-common` (BCrypt), `arc`,
`smallrye-openapi`.

## API

Autenticación: JWT en `Authorization: Bearer <token>` en todas las llamadas salvo
register/login. Cada recurso filtra SIEMPRE por `owner = usuario del token`
(multi-tenancy: nadie ve recursos ajenos).

| Método | URI | Descripción |
|--------|-----|-------------|
| POST | /auth/register | Crea usuario (201 + Location, 409 si existe) |
| POST | /auth/login | Valida credenciales → 200 + `{"token": JWT}` (401 si falla) |
| GET | /auth/me | Usuario del token |
| GET | /worlds | Mundos disponibles (tarjetas del dashboard) |
| GET | /sessions | Tus sesiones |
| POST | /sessions | Body `{"world":"diff_drive"}` → 201: calcula id/puertos, crea contenedor |
| GET | /sessions/{id} | Detalle (404 si no es tuya o no existe) |
| DELETE | /sessions/{id} | Para el contenedor, status=stopped (204; idempotente) |
| GET | /trainings | Tus trabajos RL |
| POST | /trainings | Body `{"algorithm":"PPO","env":"g1-reach-training","steps":3000000,"actors":4}` → 201 |
| GET | /trainings/{id} | Estado refrescado, reward, éxito y, con el orquestador, `job` (progreso, curva, resultado) |
| PATCH | /trainings/{id} | Body `{"actors":6}`: cambia los actores mientras entrena |
| POST | /trainings/{id}/pause, /resume | Pausa (guarda checkpoint, libera CPU) y reanuda |
| DELETE | /trainings/{id} | Para el training |
| GET | /trainings/{id}/video | Vídeo del modelo final (404 si aún no existe) |
| GET | /trainings/{id}/model | Descarga el modelo (.npz con el orquestador, .zip con podman; 404 si aún no existe) |

Respuesta de `POST /sessions` (puertos derivados del id, plan sección 5):

```json
{"id": 0, "world": "diff_drive", "url": "https://localhost:8081",
 "password": "sjk005-seminar-user-0", "zenoh": "tcp/localhost:7448",
 "status": "running", "webPort": 8081, "zenohPort": 7448, "createdAt": "..."}
```

Contrato con el módulo RL (rol D): el contenedor `rl-<id>` monta `models-dir` en
`/models` y `train.py` escribe allí `rl-<id>.zip` (modelo) y `rl-<id>.json`
(`{"steps_done": n, "reward": x, "status": "done"}`) para el progreso.

JWT: firmado con RSA (`resources/jwt/*.pem`), issuer `https://simcloud.uji.es/auth`,
`upn` = username, expira en 24 h. Stateless: sin sesión en servidor.

## Launcher de contenedores (podman vs noop) — se elige en runtime

La misma imagen sirve para el servidor y para cualquier portátil:

- **`SIMCLOUD_LAUNCHER=podman`** (servidor del lab): la API corre en un contenedor
  con el socket de podman montado y crea contenedores hermanos con GPU.
  `POST /sessions` reproduce el `run.sh` de la demo (99-CODE-DEMO) completo:
  `--gpus 1`, PASSWD, HTTPS, TURN `3478+id` y relay `65000+20·id` udp, web
  `8081+id`:8080, Zenoh `7448+id`:7447. `POST /trainings` lanza
  `podman run -d --rm --name rl-<id> --gpus 1 -v <models-dir>:/models <rl-image>
  python train.py --algo PPO --env diff_drive --steps N --out /models/rl-<id>.zip`.
- **`SIMCLOUD_LAUNCHER=noop`** (portátil): responde a TODA la API pero no crea
  contenedores (solo loguea lo que ejecutaría). Trainings quedan "running".

Configuración (`application.properties`): `simcloud.sessions.image`,
`public-host` (IP del servidor para URLs/TURN), `base-web-port`, `base-zenoh-port`,
`base-turn-port`, `relay-base-port`, `relay-ports-per-session`, `password-prefix`,
`worlds`, `simcloud.trainings.image`, `models-dir`, `algorithms`, `envs`.

## Ejecutar

### Desarrollo y tests (como en los labs del curso)

```bash
# Java 21: brew install openjdk@21
export JAVA_HOME=/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home
# Docker ligero: brew install colima && colima start
# ~/.testcontainers.properties apunta a ~/.colima/default/docker.sock
TESTCONTAINERS_RYUK_DISABLED=true ./mvnw quarkus:dev   # Dev Services levanta Postgres; Dev UI: :8080/q/dev
TESTCONTAINERS_RYUK_DISABLED=true ./mvnw test          # 21 tests (auth 6 + sessions 8 + trainings 7)
docker compose up -d    # opcional: Postgres del curso (hibernate/hibernate, develop+production)
```

### Imagen y despliegue (Dockerfile generado por Quarkus + Podman, como el plan)

```bash
# 1. Empaquetar y construir la imagen con el Dockerfile que genera Quarkus
./mvnw package -DskipTests
podman build -f src/main/docker/Dockerfile.jvm -t docker.io/<grupo>/simcloud-api .
podman login docker.io && podman push docker.io/<grupo>/simcloud-api

# 2. Servidor del lab: pod con db + api (plan del proyecto, sección 8)
podman pod create --name simcloud -p 8080:8080 -p 5432:5432
podman run -d --pod simcloud --name db \
  -e POSTGRES_PASSWORD=postgres -v ./init-db:/docker-entrypoint-initdb.d:ro postgres:18
podman run -d --pod simcloud --name api \
  -v /run/user/$UID/podman/podman.sock:/run/podman/podman.sock \
  -e SIMCLOUD_LAUNCHER=podman \
  -e SIMCLOUD_SESSIONS_PUBLIC_HOST=<IP del servidor> \
  -e QUARKUS_DATASOURCE_JDBC_URL=jdbc:postgresql://localhost:5432/production \
  docker.io/<grupo>/simcloud-api

# Nota portátil: la misma imagen se puede probar sin GPU añadiendo
# -e SIMCLOUD_LAUNCHER=noop (docker o podman), para integrar el frontend sin servidor.
```

### Probar con curl

```bash
TOKEN=$(curl -s -X POST http://localhost:8080/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"ana","password":"1234"}' | sed 's/.*"token":"\([^"]*\).*/\1/')

curl -X POST http://localhost:8080/sessions -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"world":"diff_drive"}'
curl -X POST http://localhost:8080/trainings -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"algorithm":"PPO","env":"diff_drive","steps":20000}'
curl http://localhost:8080/trainings -H "Authorization: Bearer $TOKEN"
curl -X DELETE http://localhost:8080/sessions/0 -H "Authorization: Bearer $TOKEN"
```

## Próximos pasos

1. Probar en el servidor GPU del lab con `SIMCLOUD_LAUNCHER=podman` y el socket montado (rol infra).
2. Publicar la imagen en Docker Hub del grupo (`<grupo>/simcloud-api`).
3. Cambiar las claves JWT si el repo se hace público.
