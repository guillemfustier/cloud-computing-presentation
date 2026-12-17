package es.uji.simcloud.auth.services;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import es.uji.simcloud.auth.data.SimulationSession;
import es.uji.simcloud.auth.data.Training;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.json.JsonMapper;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Instant;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Verifica el cliente HTTP del orquestador contra un stub del contrato
 * (openapi.yaml de 90-SERVER): no necesita el orquestador real ni GPU.
 */
class OrchestratorLauncherTest {

    private HttpServer server;
    private OrchestratorLauncher launcher;
    private String lastBody;
    private String lastAuth;

    /** El stub devuelve 404 en DELETE si el test lo pide. */
    private volatile boolean deleteReturns404 = false;

    @BeforeEach
    void setUp() throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/sessions", this::handle);
        server.createContext("/v1/jobs", this::handleJobs);
        server.start();
        launcher = new OrchestratorLauncher(JsonMapper.builder().build());
        launcher.baseUrl = "http://127.0.0.1:" + server.getAddress().getPort() + "/v1";
        launcher.token = "secret-token";
        launcher.maxDurationMinutes = 120;
        launcher.idleTimeoutMinutes = 15;
    }

    @AfterEach
    void tearDown() {
        server.stop(0);
    }

    private String lastJobCall;

    private static final String JOB = """
            {"id": "job_ab12", "user_id": "ana", "environment_id": "g1-reach-training",
             "status": "%s", "error": null, "actors": %d, "total_steps": 3000000, "algorithm": "PPO",
             "sessions": {"learner": "running", "actors_running": 4, "actors_starting": 0},
             "progress": {"version": 40, "env_steps": 655360, "wall_s": 80.0, "steps_per_s": 8100.0,
                          "actors": 4, "mean_return": -35.5, "success_rate": 0.25},
             "result": %s, "history": [{"env_steps": 16384, "wall_s": 2.0, "steps_per_s": 8000.0, "actors": 4}]}""";

    /** Stub de /v1/jobs: registra metodo y ruta, y responde como el orquestador. */
    private void handleJobs(HttpExchange ex) throws IOException {
        lastBody = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        String path = ex.getRequestURI().getPath();
        lastJobCall = ex.getRequestMethod() + " " + path;
        if (path.endsWith("/video")) {
            if (path.contains("job_none")) {
                respond(ex, 404, "{\"code\": \"not_found\", \"message\": \"no video\"}");
            } else {
                byte[] b = {1, 2, 3};
                ex.sendResponseHeaders(200, b.length);
                ex.getResponseBody().write(b);
                ex.close();
            }
        } else if (lastBody.contains("\"user_id\":\"busy\"")) {
            respond(ex, 409, "{\"code\": \"concurrent_limit\", \"message\": \"the user already has a training running\"}");
        } else if (ex.getRequestMethod().equals("GET")) {
            respond(ex, 200, JOB.formatted("completed", 4,
                    "{\"version\": 187, \"episodes\": 100, \"success_rate\": 0.9, \"video\": true}"));
        } else if (path.endsWith("/pause")) {
            respond(ex, 200, JOB.formatted("paused", 4, "null"));
        } else if (ex.getRequestMethod().equals("PATCH")) {
            respond(ex, 200, JOB.formatted("running", 6, "null"));
        } else if (ex.getRequestMethod().equals("DELETE")) {
            respond(ex, 202, JOB.formatted("stopped", 4, "null"));
        } else {
            respond(ex, 201, JOB.formatted("queued", 4, "null"));
        }
    }

    private void handle(HttpExchange ex) throws IOException {
        lastBody = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        lastAuth = ex.getRequestHeaders().getFirst("Authorization");
        String path = ex.getRequestURI().getPath();
        switch (ex.getRequestMethod()) {
            case "POST" -> {
                if (path.endsWith("/access-token")) {
                    respond(ex, 200, """
                            {"token": "one-time", "url": "https://server/_sim/enter?token=one-time",
                             "expires_at": "2026-12-12T12:00:00Z"}""");
                } else if (lastBody.contains("gazebo-shapes")) {
                    // Entorno rechazado por el orquestador (p.ej. max_concurrent_sessions)
                    respond(ex, 409, "{\"detail\": \"max_concurrent_sessions\"}");
                } else {
                    // POST /sessions: primero queued sin escritorio todavia
                    respond(ex, 201, """
                            {"id": "ses_7f3a9c", "user_id": "ana",
                             "environment_id": "gazebo-diff-drive",
                             "status": "queued", "desktop": null, "ros": null}""");
                }
            }
            case "GET" -> respond(ex, 200, """
                    {"id": "ses_7f3a9c", "status": "running",
                     "desktop": {"url": "https://server/"},
                     "ros": {"distro": "jazzy", "zenoh_endpoint": "tcp/server:41000",
                             "username": "ses_7f3a9c", "password": "zenohpass",
                             "zenoh_config_override": "mode=\\"client\\"",
                             "tunnel": null}}""");
            case "DELETE" -> {
                if (deleteReturns404) {
                    respond(ex, 404, "{\"detail\": \"not found\"}");
                } else {
                    respond(ex, 204, "");
                }
            }
            default -> respond(ex, 405, "");
        }
    }

    @Test
    void startSessionMandaElContratoYRellenaLaSesion() {
        SimulationSession s = new SimulationSession();
        s.world = "gazebo-diff-drive";

        launcher.startSession(s, "ana");

        // Peticion segun contrato: user_id, environment_id y limits requeridos
        assertTrue(lastBody.contains("\"user_id\":\"ana\""), lastBody);
        assertTrue(lastBody.contains("\"environment_id\":\"gazebo-diff-drive\""), lastBody);
        assertTrue(lastBody.contains("\"max_duration_minutes\":120"), lastBody);
        assertTrue(lastBody.contains("\"idle_timeout_minutes\":15"), lastBody);
        assertEquals("Bearer secret-token", lastAuth);
        // Respuesta: id del orquestador y su status; sin escritorio aun
        assertEquals("ses_7f3a9c", s.orchestratorId);
        assertEquals("queued", s.status);
        assertNull(s.desktopUrl);
        assertNull(s.zenohEndpoint);
    }

    @Test
    void refreshSessionSincronizaEstadoYAccesos() {
        SimulationSession s = ownSession();

        launcher.refreshSession(s);

        assertEquals("running", s.status);
        assertEquals("https://server/", s.desktopUrl);
        assertEquals("tcp/server:41000", s.zenohEndpoint);
        assertEquals("ses_7f3a9c", s.zenohUser);
        assertEquals("zenohpass", s.zenohPassword);
        assertEquals("mode=\"client\"", s.zenohConfig);
    }

    @Test
    void stopSessionEsIdempotenteAunqueYaNoExista() {
        SimulationSession s = ownSession();
        deleteReturns404 = true;

        launcher.stopSession(s); // no debe lanzar

        deleteReturns404 = false;
    }

    @Test
    void desktopLinkDevuelveElEnlaceDeUnSoloUso() {
        SimulationSession s = ownSession();

        ContainerLauncher.DesktopLink link = launcher.desktopLink(s);

        assertEquals("https://server/_sim/enter?token=one-time", link.url());
        assertEquals("one-time", link.token());
        assertEquals(Instant.parse("2026-12-12T12:00:00Z"), link.expiresAt());
    }

    @Test
    void unErrorDelOrquestadorSeConvierteEnMensajeClaro() {
        SimulationSession s = new SimulationSession();
        s.world = "gazebo-shapes"; // el stub responde 409 a este entorno

        IllegalStateException e = assertThrows(IllegalStateException.class,
                () -> launcher.startSession(s, "ana"));
        assertTrue(e.getMessage().contains("409"), e.getMessage());
        assertTrue(e.getMessage().contains("max_concurrent_sessions"), e.getMessage());
    }

    @Test
    void startTrainingCreaUnJobConElDueno() {
        Training t = new Training("PPO", "g1-reach-training", 3000000);
        t.id = 7;
        t.actors = 4;

        launcher.startTraining(t, "ana");

        assertEquals("POST /v1/jobs", lastJobCall);
        assertTrue(lastBody.contains("\"user_id\":\"ana\""), lastBody);
        assertTrue(lastBody.contains("\"environment_id\":\"g1-reach-training\""), lastBody);
        assertTrue(lastBody.contains("\"actors\":4"), lastBody);
        assertTrue(lastBody.contains("\"total_steps\":3000000"), lastBody);
        assertEquals("job_ab12", t.orchestratorJobId);
        assertEquals("queued", t.status);
    }

    @Test
    void refreshTrainingCopiaEstadoProgresoYResultado() {
        Training t = ownTraining();

        var job = launcher.refreshTraining(t);

        assertEquals("GET /v1/jobs/job_ab12", lastJobCall);
        assertEquals("completed", t.status);
        assertEquals(0.9, t.successRate);   // la evaluacion final gana al progreso (0.25)
        assertEquals(-35.5, t.reward);
        assertEquals(1, job.path("history").size());
    }

    @Test
    void pausarEscalarYPararUsanSusRutas() {
        Training t = ownTraining();

        launcher.pauseTraining(t);
        assertEquals("POST /v1/jobs/job_ab12/pause", lastJobCall);
        assertEquals("paused", t.status);

        launcher.scaleTraining(t, 6);
        assertEquals("PATCH /v1/jobs/job_ab12", lastJobCall);
        assertTrue(lastBody.contains("\"actors\":6"), lastBody);
        assertEquals(6, t.actors);

        launcher.stopTraining(t);
        assertEquals("DELETE /v1/jobs/job_ab12", lastJobCall);
        assertEquals("stopped", t.status);
    }

    @Test
    void elVideoLlegaEnBytesONull() {
        assertArrayEquals(new byte[]{1, 2, 3}, launcher.trainingVideo(ownTraining()));
        Training none = ownTraining();
        none.orchestratorJobId = "job_none";
        assertNull(launcher.trainingVideo(none));
    }

    @Test
    void unTrainingRechazadoDaElMensajeDelOrquestador() {
        Training t = new Training("PPO", "g1-reach-training", 1000);
        IllegalStateException e = assertThrows(IllegalStateException.class,
                () -> launcher.startTraining(t, "busy"));
        assertTrue(e.getMessage().contains("409"), e.getMessage());
        assertTrue(e.getMessage().contains("already has a training"), e.getMessage());
    }

    private Training ownTraining() {
        Training t = new Training("PPO", "g1-reach-training", 3000000);
        t.id = 7;
        t.status = "running";
        t.orchestratorJobId = "job_ab12";
        return t;
    }

    private SimulationSession ownSession() {
        SimulationSession s = new SimulationSession();
        s.id = 0;
        s.world = "gazebo-diff-drive";
        s.status = "queued";
        s.orchestratorId = "ses_7f3a9c";
        return s;
    }

    private static void respond(HttpExchange ex, int code, String body) throws IOException {
        byte[] b = body.getBytes(StandardCharsets.UTF_8);
        ex.getResponseHeaders().add("Content-Type", "application/json");
        ex.sendResponseHeaders(code, b.length == 0 ? -1 : b.length);
        if (b.length > 0) {
            ex.getResponseBody().write(b);
        }
        ex.close();
    }
}
