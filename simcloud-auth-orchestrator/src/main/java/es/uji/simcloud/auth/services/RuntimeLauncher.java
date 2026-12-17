package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.SimulationSession;
import es.uji.simcloud.auth.data.Training;
import jakarta.enterprise.context.ApplicationScoped;
import org.eclipse.microprofile.config.inject.ConfigProperty;
import tools.jackson.databind.JsonNode;

import jakarta.inject.Inject;

/**
 * El unico launcher que inyectan los recursos. Elige EN RUNTIME (no en build)
 * entre podman, noop y orchestrator con la propiedad {@code simcloud.launcher}:
 * la misma imagen sirve para el servidor del lab (podman + GPU + socket
 * montado), para un portatil ({@code -e SIMCLOUD_LAUNCHER=noop}, responde a
 * toda la API sin crear nada) y para la integracion con el orquestador
 * ({@code SIMCLOUD_LAUNCHER=orchestrator}: las sesiones las crea el
 * orquestador via REST con token de servicio).
 *
 * Los trainings siguen la misma regla: con el orquestador son jobs suyos
 * (POST /jobs, 93-TRAINING); con podman, contenedores rl-&lt;id&gt; locales.
 */
@ApplicationScoped
public class RuntimeLauncher implements ContainerLauncher, TrainingLauncher {

    @ConfigProperty(name = "simcloud.launcher")
    String launcher;

    @Inject
    PodmanLauncher podman;

    @Inject
    NoopLauncher noop;

    @Inject
    OrchestratorLauncher orchestrator;

    @Override
    public void startSession(SimulationSession session, String owner) {
        currentSession().startSession(session, owner);
    }

    @Override
    public void stopSession(SimulationSession session) {
        currentSession().stopSession(session);
    }

    @Override
    public void refreshSession(SimulationSession session) {
        currentSession().refreshSession(session);
    }

    @Override
    public DesktopLink desktopLink(SimulationSession session) {
        return currentSession().desktopLink(session);
    }

    @Override
    public void startTraining(Training training) {
        currentTraining().startTraining(training);
    }

    @Override
    public boolean isRunning(int id) {
        return currentTraining().isRunning(id);
    }

    @Override
    public void startTraining(Training training, String owner) {
        currentTraining().startTraining(training, owner);
    }

    @Override
    public JsonNode refreshTraining(Training training) {
        return currentTraining().refreshTraining(training);
    }

    @Override
    public void stopTraining(Training training) {
        currentTraining().stopTraining(training);
    }

    @Override
    public void pauseTraining(Training training) {
        currentTraining().pauseTraining(training);
    }

    @Override
    public void resumeTraining(Training training) {
        currentTraining().resumeTraining(training);
    }

    @Override
    public void scaleTraining(Training training, int actors) {
        currentTraining().scaleTraining(training, actors);
    }

    @Override
    public byte[] trainingVideo(Training training) {
        return currentTraining().trainingVideo(training);
    }

    @Override
    public byte[] trainingModel(Training training) {
        return currentTraining().trainingModel(training);
    }

    private ContainerLauncher currentSession() {
        if ("noop".equalsIgnoreCase(launcher)) {
            return noop;
        }
        if ("orchestrator".equalsIgnoreCase(launcher)) {
            return orchestrator;
        }
        return podman;
    }

    /** Con el orquestador, los trainings son jobs suyos (POST /jobs); si no, podman o noop. */
    private TrainingLauncher currentTraining() {
        if (isNoop()) {
            return noop;
        }
        return "orchestrator".equalsIgnoreCase(launcher) ? orchestrator : podman;
    }

    private boolean isNoop() {
        return "noop".equalsIgnoreCase(launcher);
    }
}
