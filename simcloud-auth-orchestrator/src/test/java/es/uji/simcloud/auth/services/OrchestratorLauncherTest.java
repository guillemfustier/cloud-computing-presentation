package es.uji.simcloud.auth.services;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import es.uji.simcloud.auth.data.SimulationSession;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.json.JsonMapper;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Instant;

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
