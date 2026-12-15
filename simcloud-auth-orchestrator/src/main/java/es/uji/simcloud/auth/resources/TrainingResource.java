package es.uji.simcloud.auth.resources;

import tools.jackson.databind.JsonNode;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.json.JsonMapper;
import es.uji.simcloud.auth.data.Training;
import es.uji.simcloud.auth.services.RuntimeLauncher;
import es.uji.simcloud.auth.services.TrainingDAO;
import io.quarkus.security.Authenticated;
import jakarta.inject.Inject;
import jakarta.ws.rs.Consumes;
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
import org.jboss.logging.Logger;

import java.net.URI;
import java.nio.file.Files;

import java.nio.file.Paths;
import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * Recurso REST de trabajos de entrenamiento RL (plan del proyecto, seccion
 * 5). Igual que /sessions: stateless con JWT y filtro por owner. El trabajo
 * "vivo" es un contenedor hermano rl-&lt;id&gt; en GPU; el progreso llega
 * por el JSON que escribe train.py en el volumen compartido.
 */
@Path("/trainings")
@Authenticated
public class TrainingResource {

    private static final Logger LOG = Logger.getLogger(TrainingResource.class);

    @Inject
    TrainingDAO dao;

    @Inject
    RuntimeLauncher launcher;

    @Inject
    JsonWebToken jwt;

    @Inject
    JsonMapper mapper;

    @ConfigProperty(name = "simcloud.trainings.models-dir")
    String modelsDir;

    @ConfigProperty(name = "simcloud.trainings.algorithms")
    List<String> algorithms;

    @ConfigProperty(name = "simcloud.trainings.envs")
    List<String> envs;

    /** Cuerpo del POST /trainings. */
    public record TrainingRequest(String algorithm, String env, Integer steps) {
    }

    /** Representacion que viaja al frontend. */
    public record TrainingResponse(int id, String algorithm, String env, int steps,
                                   String status, Double reward, Integer progress,
                                   Instant createdAt) {
    }

    /** Progreso escrito por train.py en el volumen compartido. */
    private record Progress(Integer stepsDone, Double reward, String status) {
    }

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    public List<TrainingResponse> list() {
        return dao.findByOwner(jwt.getName()).stream()
                .map(t -> toResponse(t, null))
                .toList();
    }

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    public Response create(TrainingRequest request) {
        if (request.algorithm() == null || !algorithms.contains(request.algorithm())
                || request.env() == null || !envs.contains(request.env())
                || request.steps() == null || request.steps() <= 0) {
            return Response.status(Response.Status.BAD_REQUEST).build();
        }
        // 1. persistir con id SERIAL para poder nombrar el contenedor rl-<id>
        Training t = new Training(request.algorithm(), request.env(), request.steps());
        t.status = "queued";
        dao.create(t, jwt.getName());
        t.modelPath = Paths.get(modelsDir, "rl-" + t.id + ".zip").toString();
        // 2. contenedor hermano de entrenamiento; si falla, error claro
        try {
            launcher.startTraining(t);
            t.status = "running";
        } catch (RuntimeException e) {
            t.status = "failed";
            dao.update(t);
            return Response.status(Response.Status.SERVICE_UNAVAILABLE)
                    .entity(Map.of("error", "could not start the training container: " + e.getMessage()))
                    .build();
        }
        dao.update(t);
        URI location = UriBuilder.fromResource(TrainingResource.class)
                .path("/{id}")
                .build(t.id);
        return Response.created(location).entity(toResponse(t, null)).build();
    }

    @GET
    @Path("/{id}")
    @Produces(MediaType.APPLICATION_JSON)
    public Response get(@PathParam("id") int id) {
        Training t = findOwn(id);
        if (t == null) {
            return Response.status(Response.Status.NOT_FOUND).build();
        }
        Progress progress = refresh(t);
        return Response.ok(toResponse(t, progress)).build();
    }

    @GET
    @Path("/{id}/model")
    @Produces(MediaType.APPLICATION_OCTET_STREAM)
    public Response model(@PathParam("id") int id) {
        Training t = findOwn(id);
        if (t == null || t.modelPath == null || !Files.exists(Paths.get(t.modelPath))) {
            return Response.status(Response.Status.NOT_FOUND).build();
        }
        return Response.ok(Paths.get(t.modelPath).toFile())
                .header("Content-Disposition", "attachment; filename=rl-" + id + ".zip")
                .build();
    }

    /**
     * Sincroniza el estado persistido con la realidad (contenedor + ficheros
     * del volumen): running si rl-<id> vive; done si ya esta el .zip;
     * failed si desaparecio sin dejar modelo. Devuelve el progreso leido.
     */
    private Progress refresh(Training t) {
        if (!"queued".equals(t.status) && !"running".equals(t.status)) {
            return null;
        }
        Progress p = readProgress(t.id);
        if (p != null && p.reward() != null) {
            t.reward = p.reward();
        }
        if (launcher.isRunning(t.id)) {
            t.status = "running";
        } else if (Files.exists(Paths.get(t.modelPath))) {
            t.status = "done";
        } else {
            t.status = "failed";
        }
        dao.update(t);
        return p;
    }

    private Progress readProgress(int id) {
        java.nio.file.Path file = Paths.get(modelsDir, "rl-" + id + ".json");
        if (!Files.exists(file)) {
            return null;
        }
        try {
            JsonNode n = mapper.readTree(file.toFile());
            return new Progress(
                    n.hasNonNull("steps_done") ? n.get("steps_done").asInt() : null,
                    n.hasNonNull("reward") ? n.get("reward").asDouble() : null,
                    n.hasNonNull("status") ? n.get("status").asText() : null);
        } catch (JacksonException e) {
            LOG.warnf("No se pudo leer el progreso de rl-%d: %s", id, e.getMessage());
            return null;
        }
    }

    /** El training solo si es del usuario del token; si no, null (404). */
    private Training findOwn(int id) {
        Training t = dao.findById(id);
        return t != null && t.owner.username.equals(jwt.getName()) ? t : null;
    }

    private TrainingResponse toResponse(Training t, Progress p) {
        return new TrainingResponse(t.id, t.algorithm, t.env, t.steps, t.status,
                t.reward, p == null ? null : p.stepsDone(), t.createdAt);
    }
}
