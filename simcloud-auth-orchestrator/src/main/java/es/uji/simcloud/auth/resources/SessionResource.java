package es.uji.simcloud.auth.resources;

import es.uji.simcloud.auth.data.SimulationSession;
import es.uji.simcloud.auth.services.ContainerLauncher;
import es.uji.simcloud.auth.services.RuntimeLauncher;
import es.uji.simcloud.auth.services.SessionDAO;
import io.quarkus.security.Authenticated;
import jakarta.inject.Inject;
import jakarta.ws.rs.Consumes;
import jakarta.ws.rs.DELETE;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.POST;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.PathParam;
import jakarta.ws.rs.Produces;
import jakarta.ws.rs.core.MediaType;
import jakarta.ws.rs.core.Response;
import jakarta.ws.rs.core.UriBuilder;
import org.eclipse.microprofile.config.inject.ConfigProperty;
import org.eclipse.microprofile.jwt.JsonWebToken;

import java.net.URI;
import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * Recurso REST de sesiones de simulacion (plan del proyecto, seccion 5).
 * REST stateless: cada peticion llega con JWT (Authorization: Bearer) y el
 * servidor filtra SIEMPRE por owner = usuario del token — un usuario solo ve
 * y gestiona sus sesiones (multi-tenancy). Quien materializa la sesion lo
 * decide el launcher en runtime: contenedor local selkies-&lt;id&gt;
 * (podman/noop) o sesion remota en el orquestador con token de servicio
 * ({@code simcloud.launcher=orchestrator}, contrato 90-SERVER openapi.yaml).
 */
@Path("/sessions")
@Authenticated
public class SessionResource {

    @Inject
    SessionDAO dao;

    @Inject
    RuntimeLauncher launcher;

    @Inject
    JsonWebToken jwt;

    @ConfigProperty(name = "simcloud.sessions.base-web-port")
    int baseWebPort;

    @ConfigProperty(name = "simcloud.sessions.base-zenoh-port")
    int baseZenohPort;

    @ConfigProperty(name = "simcloud.sessions.public-host")
    String publicHost;

    @ConfigProperty(name = "simcloud.sessions.password-prefix")
    String passwordPrefix;

    @ConfigProperty(name = "simcloud.sessions.worlds")
    List<String> worlds;

    /** Cuerpo del POST /sessions: el entorno elegido en el dashboard. */
    public record SessionRequest(String world) {
    }

    /**
     * Representacion que viaja al frontend. Con el orquestador, url/zenoh
     * vienen de su respuesta y se anaden las credenciales Zenoh y el id del
     * orquestador; con podman/noop se calculan de publicHost y los puertos.
     */
    public record SessionResponse(int id, String world, String url, String password,
                                  String zenoh, String status, int webPort, int zenohPort,
                                  Instant createdAt, String orchestratorId,
                                  String zenohUser, String zenohPassword,
                                  String zenohConfig) {
    }

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    public List<SessionResponse> list() {
        return dao.findByOwner(jwt.getName()).stream()
                .map(this::toResponse)
                .toList();
    }

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    public Response create(SessionRequest request) {
        if (request.world() == null || !worlds.contains(request.world())) {
            return Response.status(Response.Status.BAD_REQUEST).build();
        }
        // 1. id libre (0, 1, 2...) y puertos derivados. Con podman/noop son
        //    los reales; con el orquestador se ignoran (los puertos los
        //    gestiona el: slots tras su Traefik).
        int id = dao.nextId();
        SimulationSession s = new SimulationSession();
        s.id = id;
        s.world = request.world();
        s.webPort = baseWebPort + id;
        s.zenohPort = baseZenohPort + id;
        s.password = passwordPrefix + id;
        s.status = "running";
        s.createdAt = Instant.now();
        // 2. contenedor hermano o sesion en el orquestador; si falla, error claro
        try {
            launcher.startSession(s, jwt.getName());
        } catch (RuntimeException e) {
            return Response.status(Response.Status.SERVICE_UNAVAILABLE)
                    .entity(Map.of("error", "could not start the session: " + e.getMessage()))
                    .build();
        }
        // 3. persistir y devolver la representacion (201 + Location); con el
        //    orquestador el status puede ser queued/starting/running
        dao.create(s, jwt.getName());
        URI location = UriBuilder.fromResource(SessionResource.class)
                .path("/{id}")
                .build(id);
        return Response.created(location).entity(toResponse(s)).build();
    }

    @GET
    @Path("/{id}")
    @Produces(MediaType.APPLICATION_JSON)
    public Response get(@PathParam("id") int id) {
        SimulationSession s = findOwn(id);
        if (s == null) {
            return Response.status(Response.Status.NOT_FOUND).build();
        }
        // Como TrainingResource.refresh(): sincroniza con la realidad (el
        // orquestador expira sesiones y las para por inactividad solo).
        launcher.refreshSession(s);
        dao.update(s);
        return Response.ok(toResponse(s)).build();
    }

    @DELETE
    @Path("/{id}")
    public Response delete(@PathParam("id") int id) {
        SimulationSession s = findOwn(id);
        if (s == null) {
            return Response.status(Response.Status.NOT_FOUND).build();
        }
        launcher.stopSession(s);
        s.status = "stopped";
        dao.update(s);
        return Response.noContent().build();
    }

    /**
     * Enlace de un solo uso (2 min) para abrir el escritorio en el navegador:
     * lo emite el orquestador ({@code POST /sessions/{id}/access-token}).
     * Con podman/noop no existe ese flujo (se entra con url+password) → 409.
     */
    @POST
    @Path("/{id}/desktop-link")
    @Produces(MediaType.APPLICATION_JSON)
    public Response desktopLink(@PathParam("id") int id) {
        SimulationSession s = findOwn(id);
        if (s == null) {
            return Response.status(Response.Status.NOT_FOUND).build();
        }
        try {
            ContainerLauncher.DesktopLink link = launcher.desktopLink(s);
            if (link == null) {
                return Response.status(Response.Status.CONFLICT)
                        .entity(Map.of("error", "desktop-link requires the orchestrator launcher"))
                        .build();
            }
            Map<String, Object> body = new HashMap<>();
            body.put("url", link.url());
            body.put("token", link.token());
            if (link.expiresAt() != null) {
                body.put("expiresAt", link.expiresAt().toString());
            }
            return Response.ok(body).build();
        } catch (RuntimeException e) {
            return Response.status(Response.Status.SERVICE_UNAVAILABLE)
                    .entity(Map.of("error", "could not get the desktop link: " + e.getMessage()))
                    .build();
        }
    }

    /**
     * La sesion solo si es del usuario del token; si no existe o es de otro,
     * null → 404 (sin filtrar a terceros que sesiones hay).
     */
    private SimulationSession findOwn(int id) {
        SimulationSession s = dao.findById(id);
        return s != null && s.owner.username.equals(jwt.getName()) ? s : null;
    }

    private SessionResponse toResponse(SimulationSession s) {
        String url = s.desktopUrl != null
                ? s.desktopUrl : "https://" + publicHost + ":" + s.webPort;
        String zenoh = s.zenohEndpoint != null
                ? s.zenohEndpoint : "tcp/" + publicHost + ":" + s.zenohPort;
        // Con el orquestador el escritorio no se abre con password sino con
        // el enlace de un solo uso (POST /{id}/desktop-link); las credenciales
        // que importa el usuario son las de Zenoh.
        String password = s.orchestratorId != null ? null : s.password;
        return new SessionResponse(s.id, s.world, url, password, zenoh,
                s.status, s.webPort, s.zenohPort, s.createdAt,
                s.orchestratorId, s.zenohUser, s.zenohPassword, s.zenohConfig);
    }
}
