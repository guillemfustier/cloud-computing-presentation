package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.SimulationSession;
import es.uji.simcloud.auth.data.Training;
import jakarta.enterprise.context.ApplicationScoped;
import org.jboss.logging.Logger;

import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Launcher de desarrollo/test: no crea nada, solo registra lo que
 * ejecutaria. Las sesiones quedan "running" para siempre y los trainings
 * igual (en memoria), asi se puede probar toda la logica REST en el portatil
 * sin GPU ni podman ni orquestador.
 */
@ApplicationScoped
public class NoopLauncher implements ContainerLauncher, TrainingLauncher {

    private static final Logger LOG = Logger.getLogger(NoopLauncher.class);

    private final Set<Integer> runningTrainings = ConcurrentHashMap.newKeySet();

    @Override
    public void startSession(SimulationSession session, String owner) {
        LOG.infof("[noop] simularia: podman run -d --rm --name selkies-%d "
                        + "--gpus 1 -e PASSWD=%s -p %d:8080 -p %d:7447 (mundo %s, owner %s)",
                session.id, session.password, session.webPort, session.zenohPort,
                session.world, owner);
    }

    @Override
    public void stopSession(SimulationSession session) {
        LOG.infof("[noop] simularia: podman stop selkies-%d", session.id);
    }

    /** Sin nada detras no hay realidad que sincronizar: no-op. */
    @Override
    public void refreshSession(SimulationSession session) {
    }

    /** Sin orquestador no hay enlace de un solo uso. */
    @Override
    public DesktopLink desktopLink(SimulationSession session) {
        return null;
    }

    @Override
    public void startTraining(Training training) {
        runningTrainings.add(training.id);
        LOG.infof("[noop] simularia: podman run -d --rm --name rl-%d --gpus 1 "
                        + "train.py --algo %s --env %s --steps %d",
                training.id, training.algorithm, training.env, training.steps);
    }

    @Override
    public boolean isRunning(int id) {
        return runningTrainings.contains(id);
    }

    @Override
    public void stopTraining(Training training) {
        runningTrainings.remove(training.id);
        training.status = "stopped";
        LOG.infof("[noop] simularia: parar el training %d", training.id);
    }

    @Override
    public void pauseTraining(Training training) {
        if (!"running".equals(training.status) && !"queued".equals(training.status)) {
            throw new IllegalStateException("training is " + training.status);
        }
        training.status = "paused";
    }

    @Override
    public void resumeTraining(Training training) {
        if (!"paused".equals(training.status)) {
            throw new IllegalStateException("training is " + training.status);
        }
        training.status = "running";
    }

    @Override
    public void scaleTraining(Training training, int actors) {
        training.actors = actors;
    }
}
