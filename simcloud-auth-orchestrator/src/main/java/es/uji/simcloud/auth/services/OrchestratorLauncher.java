package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.SimulationSession;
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
 * Los trainings RL NO estan en el contrato del orquestador: siguen
 * lanzandose en local (ver {@link RuntimeLauncher}).
 */
@ApplicationScoped
public class OrchestratorLauncher implements ContainerLauncher {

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
        } catch (RuntimeException ignored) {
            // no era JSON: se devuelve un recorte tal cual
        }
        return body.length() > 200 ? body.substring(0, 200) + "..." : body;
    }
}
