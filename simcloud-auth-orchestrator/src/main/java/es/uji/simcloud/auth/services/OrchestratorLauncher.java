package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.SimulationSession;
import es.uji.simcloud.auth.data.Training;
import jakarta.enterprise.context.ApplicationScoped;
import jakarta.inject.Inject;
import org.eclipse.microprofile.config.inject.ConfigProperty;
import org.jboss.logging.Logger;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.Map;

/**
 * Launcher que delega las sesiones en el orquestador del servidor (90-SERVER,
 * rama develop-server del repo del seminario): la API no crea contenedores,
 * habla con su REST segun el contrato openapi.yaml con un token de servicio
 * ({@code SIM_API_TOKEN}). Es la "solucion A" de la integracion: simcloud-auth
 * posee usuarios y JWT; el orquestador posee contenedores, puertos y GPU.
 *
 * Los trainings tambien van al orquestador: cada uno es un job (POST /jobs) de un
 * entorno de tipo training, con un learner y N actores (93-TRAINING del repo del
 * seminario). Aqui se guarda quien es el dueno; el orquestador, el resto.
 */
@ApplicationScoped
public class OrchestratorLauncher implements ContainerLauncher, TrainingLauncher {

    private static final Logger LOG = Logger.getLogger(OrchestratorLauncher.class);

    private static final Duration TIMEOUT = Duration.ofSeconds(30);

    @ConfigProperty(name = "simcloud.orchestrator.base-url")
    String baseUrl;

    /** Token de servicio compartido: el SIM_API_TOKEN del .env del orquestador. */
    @ConfigProperty(name = "simcloud.orchestrator.token")
    String token;

    /** Limits que la plataforma pide al crear cada sesion (openapi.yaml: requeridos). */
    @ConfigProperty(name = "simcloud.orchestrator.max-duration-minutes")
    int maxDurationMinutes;

    @ConfigProperty(name = "simcloud.orchestrator.idle-timeout-minutes")
    int idleTimeoutMinutes;

    private final JsonMapper mapper;

    private final HttpClient http = HttpClient.newHttpClient();

    @Inject
    public OrchestratorLauncher(JsonMapper mapper) {
        this.mapper = mapper;
    }

    /**
     * POST /sessions {user_id, environment_id, limits}: el owner es el
     * username del JWT (id opaco para el orquestador, que confia en la
     * plataforma) y el mundo es el id de entorno del catalogo. La respuesta
     * rellena la sesion: id del orquestador, status (running, queued,
     * starting...) y, cuando ya corren, escritorio y credenciales Zenoh.
     */
    @Override
    public void startSession(SimulationSession session, String owner) {
        String body = mapper.writeValueAsString(Map.of(
                "user_id", owner,
                "environment_id", session.world,
                "limits", Map.of(
                        "max_duration_minutes", maxDurationMinutes,
                        "idle_timeout_minutes", idleTimeoutMinutes)));
        JsonNode n = call("POST", "/sessions", body);
        session.orchestratorId = n.path("id").asText(null);
        session.status = n.path("status").asText("starting");
        copyAccess(session, n);
        LOG.infof("Sesion %s creada en el orquestador (entorno %s, owner %s)",
                session.orchestratorId, session.world, owner);
    }

    /** DELETE /sessions/{id}; tolerante si ya no existe (idempotente). */
    @Override
    public void stopSession(SimulationSession session) {
        if (session.orchestratorId == null) {
            return;
        }
        try {
            call("DELETE", "/sessions/" + session.orchestratorId, null);
            LOG.infof("Sesion %s parada en el orquestador", session.orchestratorId);
        } catch (IllegalStateException e) {
            // Como podman stop: si ya no existe, la sesion se marca stopped
            // igualmente; DELETE debe ser idempotente.
            LOG.warnf("orquestador fallo al parar %s (ya no existe?): %s",
                    session.orchestratorId, e.getMessage());
        }
    }

    /**
     * GET /sessions/{id}: sincroniza el estado persistido con el orquestador
     * (expira, se para por inactividad, falla...). Igual que hace
     * TrainingResource.refresh() con los contenedores rl.
     */
    @Override
    public void refreshSession(SimulationSession session) {
        if (session.orchestratorId == null) {
            return;
        }
        try {
            JsonNode n = call("GET", "/sessions/" + session.orchestratorId, null);
            if (n.hasNonNull("status")) {
                session.status = n.get("status").asText();
            }
            copyAccess(session, n);
        } catch (IllegalStateException e) {
            LOG.warnf("no se pudo refrescar %s: %s", session.orchestratorId, e.getMessage());
        }
    }

    /** POST /sessions/{id}/access-token: enlace de un solo uso para el navegador. */
    @Override
    public DesktopLink desktopLink(SimulationSession session) {
        if (session.orchestratorId == null) {
            return null;
        }
        JsonNode n = call("POST", "/sessions/" + session.orchestratorId + "/access-token", null);
        return new DesktopLink(
                n.path("url").asText(null),
                n.path("token").asText(null),
                n.hasNonNull("expires_at") ? java.time.Instant.parse(n.get("expires_at").asText()) : null);
    }

    // ------------------------------------------------------------------ trainings (jobs)

    /**
     * POST /jobs {user_id, environment_id, actors, total_steps}: el owner y el entorno como en
     * las sesiones. Rellena el id del job, su estado y los actores que pidio.
     */
    @Override
    public void startTraining(Training training) {
        startTraining(training, training.owner.username);
    }

    @Override
    public void startTraining(Training training, String owner) {
        java.util.Map<String, Object> req = new java.util.HashMap<>();
        req.put("user_id", owner);
        req.put("environment_id", training.env);
        req.put("total_steps", training.steps);
        req.put("metadata", Map.of("platform_training_id", String.valueOf(training.id)));
        if (training.actors != null) {
            req.put("actors", training.actors);
        }
        JsonNode n = call("POST", "/jobs", mapper.writeValueAsString(req));
        training.orchestratorJobId = n.path("id").asText(null);
        training.status = n.path("status").asText("queued");
        training.actors = n.path("actors").asInt(training.actors == null ? 1 : training.actors);
        LOG.infof("Training %d creado en el orquestador como %s (%s, %d actores, %d pasos)",
                training.id, training.orchestratorJobId, training.env, training.actors, training.steps);
    }

    /** Los jobs no son contenedores rl-<id>: su estado viene de refreshTraining. */
    @Override
    public boolean isRunning(int id) {
        return false;
    }

    @Override
    public JsonNode refreshTraining(Training training) {
        if (training.orchestratorJobId == null) {
            return null;
        }
        JsonNode job = call("GET", "/jobs/" + training.orchestratorJobId, null);
        copyJob(training, job);
        return job;
    }

    @Override
    public void stopTraining(Training training) {
        copyJob(training, call("DELETE", "/jobs/" + jobId(training), null));
    }

    @Override
    public void pauseTraining(Training training) {
        copyJob(training, call("POST", "/jobs/" + jobId(training) + "/pause", null));
    }

    @Override
    public void resumeTraining(Training training) {
        copyJob(training, call("POST", "/jobs/" + jobId(training) + "/resume", null));
    }

    @Override
    public void scaleTraining(Training training, int actors) {
        copyJob(training, call("PATCH", "/jobs/" + jobId(training),
                mapper.writeValueAsString(Map.of("actors", actors))));
    }

    @Override
    public byte[] trainingVideo(Training training) {
        return training.orchestratorJobId == null ? null
                : callBytes("/jobs/" + training.orchestratorJobId + "/video");
    }

    @Override
    public byte[] trainingModel(Training training) {
        return training.orchestratorJobId == null ? null
                : callBytes("/jobs/" + training.orchestratorJobId + "/model");
    }

    private static String jobId(Training training) {
        if (training.orchestratorJobId == null) {
            throw new IllegalStateException("training " + training.id + " has no job in the orchestrator");
        }
        return training.orchestratorJobId;
    }

    /** Estado, actores, exito, reward y error del job en el Training persistido. */
    private static void copyJob(Training t, JsonNode job) {
        if (job == null) {
            return;
        }
        t.status = job.path("status").asText(t.status);
        if (job.hasNonNull("actors")) {
            t.actors = job.get("actors").asInt();
        }
        JsonNode progress = job.path("progress");
        if (progress.hasNonNull("success_rate")) {
            t.successRate = progress.get("success_rate").asDouble();
        }
        if (progress.hasNonNull("mean_return")) {
            t.reward = progress.get("mean_return").asDouble();
        }
        JsonNode result = job.path("result");
        if (result.hasNonNull("success_rate")) {
            t.successRate = result.get("success_rate").asDouble();  // the final evaluation wins
        }
        t.error = job.hasNonNull("error") ? job.get("error").asText() : null;
    }

    /** GET binario (video, modelo); null si el orquestador dice 404. */
    private byte[] callBytes(String path) {
        HttpRequest req = HttpRequest.newBuilder(URI.create(baseUrl + path))
                .timeout(Duration.ofSeconds(120))
                .header("Authorization", "Bearer " + token)
                .GET().build();
        HttpResponse<byte[]> r;
        try {
            r = http.send(req, HttpResponse.BodyHandlers.ofByteArray());
        } catch (IOException e) {
            throw new IllegalStateException("orchestrator inalcanzable en " + baseUrl + ": " + e.getMessage(), e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("interrumpido llamando al orquestador", e);
        }
        if (r.statusCode() == 404) {
            return null;
        }
        if (r.statusCode() / 100 != 2) {
            throw new IllegalStateException("orchestrator " + r.statusCode());
        }
        return r.body();
    }

    /** Escritorio y credenciales Zenoh del Session del orquestador (si ya corren). */
    private void copyAccess(SimulationSession s, JsonNode n) {
        JsonNode desktop = n.path("desktop");
        s.desktopUrl = desktop.isObject() && desktop.hasNonNull("url")
                ? desktop.get("url").asText() : null;
        JsonNode ros = n.path("ros");
        if (ros.isObject()) {
            s.zenohEndpoint = ros.path("zenoh_endpoint").asText(null);
            s.zenohUser = ros.path("username").asText(null);
            s.zenohPassword = ros.path("password").asText(null);
            s.zenohConfig = ros.path("zenoh_config_override").asText(null);
        } else {
            s.zenohEndpoint = null;
            s.zenohUser = null;
            s.zenohPassword = null;
            s.zenohConfig = null;
        }
    }

    /**
     * Llamada HTTP al orquestador: Authorization Bearer con el token de
     * servicio. 2xx → JsonNode de la respuesta (null si no hay cuerpo);
     * cualquier otra cosa → IllegalStateException con el mensaje claro.
     */
    private JsonNode call(String method, String path, String body) {
        HttpRequest.Builder b = HttpRequest.newBuilder(URI.create(baseUrl + path))
                .timeout(TIMEOUT)
                .header("Authorization", "Bearer " + token)
                .header("Accept", "application/json");
        if (body == null) {
            b.method(method, HttpRequest.BodyPublishers.noBody());
        } else {
            b.method(method, HttpRequest.BodyPublishers.ofString(body))
                    .header("Content-Type", "application/json");
        }
        HttpResponse<String> r;
        try {
            r = http.send(b.build(), HttpResponse.BodyHandlers.ofString());
        } catch (IOException e) {
            throw new IllegalStateException("orchestrator inalcanzable en " + baseUrl
                    + " (modo mock levantado?): " + e.getMessage(), e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("interrumpido llamando al orquestador", e);
        }
        if (r.statusCode() / 100 != 2) {
            throw new IllegalStateException("orchestrator " + r.statusCode() + ": "
                    + extractError(r.body()));
        }
        return r.body() == null || r.body().isBlank() ? null : mapper.readTree(r.body());
    }

    /** FastAPI responde {"detail": "..."}; el resto se recorta. */
    private String extractError(String body) {
        if (body == null || body.isBlank()) {
            return "(sin cuerpo)";
        }
        try {
            JsonNode n = mapper.readTree(body);
            if (n.hasNonNull("detail")) {
                return n.get("detail").asText();
            }
            if (n.hasNonNull("message")) {  // the orchestrator's errors: {"code", "message"}
                return n.get("message").asText();
            }
        } catch (RuntimeException ignored) {
            // no era JSON: se devuelve un recorte tal cual
        }
        return body.length() > 200 ? body.substring(0, 200) + "..." : body;
    }
}
