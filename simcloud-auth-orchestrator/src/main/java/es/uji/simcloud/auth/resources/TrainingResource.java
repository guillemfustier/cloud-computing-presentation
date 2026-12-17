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
import jakarta.ws.rs.DELETE;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.PATCH;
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
import java.util.Set;
import java.util.function.Consumer;

/**
 * Recurso REST de trabajos de entrenamiento RL (plan del proyecto, seccion
 * 5). Igual que /sessions: stateless con JWT y filtro por owner.
 *
 * Con el orquestador (simcloud.launcher=orchestrator) cada training es un job
 * suyo (POST /jobs): un learner y N actores que entrenan con PPO (93-TRAINING).
 * Aqui se guarda de quien es; el progreso, la curva, el resultado, el video y el
 * modelo se piden al orquestador. Con podman (legacy) el training es un
 * contenedor hermano rl-&lt;id&gt; y el progreso llega por el JSON que escribe
 * train.py en el volumen compartido.
 */
@Path("/trainings")
@Authenticated
public class TrainingResource {

    private static final Logger LOG = Logger.getLogger(TrainingResource.class);

    /** Estados en los que el training aun cambia y merece la pena refrescarlo. */
    private static final Set<String> LIVE = Set.of("queued", "running", "evaluating", "paused");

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

    /** Cuerpo del POST /trainings. actors solo cuenta con el orquestador. */
    public record TrainingRequest(String algorithm, String env, Integer steps, Integer actors) {
    }

    /** Cuerpo del PATCH /trainings/{id}. */
    public record ScaleRequest(Integer actors) {
    }

    /**
     * Representacion que viaja al frontend. job: detalle del orquestador (sesiones,
     * progreso, curva de aprendizaje y resultado), solo en GET /trainings/{id}.
     */
    public record TrainingResponse(int id, String algorithm, String env, int steps,
                                   String status, Double reward, Integer progress,
                                   Instant createdAt, Integer actors, Double successRate,
                                   String error, JsonNode job) {
    }

    /** Progreso escrito por train.py en el volumen compartido (legacy). */
    private record Progress(Integer stepsDone, Double reward, String status) {
    }

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    public List<TrainingResponse> list() {
        return dao.findByOwner(jwt.getName()).stream()
                .map(t -> {
                    if (t.orchestratorJobId != null && LIVE.contains(t.status)) {
                        try {  // the ones still changing: their status from the orchestrator
                            launcher.refreshTraining(t);
                            dao.update(t);
                        } catch (RuntimeException e) {
                            LOG.warnf("no se pudo refrescar el training %d: %s", t.id, e.getMessage());
                        }
                    }
                    return toResponse(t, null, null);
                })
                .toList();
    }

    @POST
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    public Response create(TrainingRequest request) {
        if (request.algorithm() == null || !algorithms.contains(request.algorithm())
                || request.env() == null || !envs.contains(request.env())
                || request.steps() == null || request.steps() <= 0
                || (request.actors() != null && request.actors() <= 0)) {
            return Response.status(Response.Status.BAD_REQUEST).build();
        }
        // 1. persistir con id SERIAL para poder nombrar el contenedor rl-<id>
        Training t = new Training(request.algorithm(), request.env(), request.steps());
        t.actors = request.actors();
        t.status = "queued";
        dao.create(t, jwt.getName());
        t.modelPath = Paths.get(modelsDir, "rl-" + t.id + ".zip").toString();
        // 2. job en el orquestador o contenedor hermano; si falla, error claro
        try {
            launcher.startTraining(t, jwt.getName());
            if ("queued".equals(t.status) && t.orchestratorJobId == null) {
                t.status = "running";  // legacy: el contenedor ya corre
            }
        } catch (RuntimeException e) {
            t.status = "failed";
            t.error = e.getMessage();
            dao.update(t);
            int code = e.getMessage() != null && e.getMessage().contains(" 409") ? 409 : 503;
            return Response.status(code)
                    .entity(Map.of("error", "could not start the training: " + e.getMessage()))
                    .build();
        }
        dao.update(t);
        URI location = UriBuilder.fromResource(TrainingResource.class)
                .path("/{id}")
                .build(t.id);
        return Response.created(location).entity(toResponse(t, null, null)).build();
    }

    @GET
    @Path("/{id}")
    @Produces(MediaType.APPLICATION_JSON)
    public Response get(@PathParam("id") int id) {
        Training t = findOwn(id);
        if (t == null) {
            return Response.status(Response.Status.NOT_FOUND).build();
        }
        if (t.orchestratorJobId != null) {
            JsonNode job = null;
            try {
                job = launcher.refreshTraining(t);
                dao.update(t);
            } catch (RuntimeException e) {
                LOG.warnf("no se pudo refrescar el training %d: %s", id, e.getMessage());
            }
            return Response.ok(toResponse(t, null, job)).build();
        }
        Progress progress = refresh(t);
        return Response.ok(toResponse(t, progress, null)).build();
    }

    /** Para el training para siempre (no se puede reanudar). */
    @DELETE
    @Path("/{id}")
    @Produces(MediaType.APPLICATION_JSON)
    public Response stop(@PathParam("id") int id) {
        return change(id, launcher::stopTraining);
    }

    /** Para sus sesiones guardando el checkpoint: libera la CPU y se puede reanudar. */
    @POST
    @Path("/{id}/pause")
    @Produces(MediaType.APPLICATION_JSON)
    public Response pause(@PathParam("id") int id) {
        return change(id, launcher::pauseTraining);
    }

    @POST
    @Path("/{id}/resume")
    @Produces(MediaType.APPLICATION_JSON)
    public Response resume(@PathParam("id") int id) {
        return change(id, launcher::resumeTraining);
    }

    /** Cambia el numero de actores mientras entrena. */
    @PATCH
    @Path("/{id}")
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    public Response scale(@PathParam("id") int id, ScaleRequest request) {
        if (request == null || request.actors() == null || request.actors() <= 0) {
            return Response.status(Response.Status.BAD_REQUEST).build();
        }
        return change(id, t -> launcher.scaleTraining(t, request.actors()));
    }

    @GET
    @Path("/{id}/video")
    @Produces("video/mp4")
    public Response video(@PathParam("id") int id) {
        Training t = findOwn(id);
        byte[] video = t == null ? null : launcher.trainingVideo(t);
        if (video == null) {
            return Response.status(Response.Status.NOT_FOUND).build();
        }
        return Response.ok(video, "video/mp4").build();
    }

    @GET
    @Path("/{id}/model")
    @Produces(MediaType.APPLICATION_OCTET_STREAM)
    public Response model(@PathParam("id") int id) {
        Training t = findOwn(id);
        if (t == null) {
            return Response.status(Response.Status.NOT_FOUND).build();
        }
        if (t.orchestratorJobId != null) {
            byte[] model = launcher.trainingModel(t);
            if (model == null) {
                return Response.status(Response.Status.NOT_FOUND).build();
            }
            return Response.ok(model)
                    .header("Content-Disposition", "attachment; filename=training-" + id + ".npz")
                    .build();
        }
        if (t.modelPath == null || !Files.exists(Paths.get(t.modelPath))) {
            return Response.status(Response.Status.NOT_FOUND).build();
        }
        return Response.ok(Paths.get(t.modelPath).toFile())
                .header("Content-Disposition", "attachment; filename=rl-" + id + ".zip")
                .build();
    }

    /** Aplica una accion al training del usuario; 404 si no es suyo, 409 si no se puede. */
    private Response change(int id, Consumer<Training> action) {
        Training t = findOwn(id);
        if (t == null) {
            return Response.status(Response.Status.NOT_FOUND).build();
        }
        try {
            action.accept(t);
        } catch (IllegalStateException | UnsupportedOperationException e) {
            String msg = e.getMessage() == null ? "not possible now" : e.getMessage();
            int code = msg.contains("orchestrator 400") ? 400 : 409;
            return Response.status(code).entity(Map.of("error", msg)).build();
        }
        dao.update(t);
        return Response.ok(toResponse(t, null, null)).build();
    }

    /**
     * Legacy (podman): sincroniza el estado persistido con la realidad
     * (contenedor + ficheros del volumen): running si rl-<id> vive; done si
     * ya esta el .zip; failed si desaparecio sin dejar modelo.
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

    private TrainingResponse toResponse(Training t, Progress p, JsonNode job) {
        Integer stepsDone = p == null ? null : p.stepsDone();
        if (job != null && job.path("progress").hasNonNull("env_steps")) {
            stepsDone = job.path("progress").get("env_steps").asInt();
        }
        return new TrainingResponse(t.id, t.algorithm, t.env, t.steps, t.status,
                t.reward, stepsDone, t.createdAt, t.actors, t.successRate, t.error, job);
    }
}
