package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.Training;
import tools.jackson.databind.JsonNode;

/**
 * Trabajos de entrenamiento RL. El contenedor rl-&lt;id&gt; escribe el modelo
 * entrenado en el volumen compartido {@code /models} (rl-&lt;id&gt;.zip) y, si
 * quiere reportar progreso, un JSON {@code rl-<id>.json} con
 * {@code steps_done}, {@code reward} y {@code status} — contrato con el
 * modulo RL (rol D).
 */
public interface TrainingLauncher {

    /** Lanza el contenedor rl-&lt;id&gt;; si falla lanza IllegalStateException. */
    void startTraining(Training training);

    /** Si el contenedor rl-&lt;id&gt; sigue corriendo. */
    boolean isRunning(int id);

    /**
     * Lanza el training de {@code owner} (username del JWT). training.owner puede ser solo una
     * referencia JPA sin cargar, asi que el nombre llega aparte.
     */
    default void startTraining(Training training, String owner) {
        startTraining(training);
    }

    // --- Trainings via the orchestrator (POST /jobs). The legacy launchers do not support them:
    // IllegalStateException, which the resource answers with 409.

    /**
     * GET /jobs/{id}: updates status, successRate, reward and error of the training and returns
     * the job's detail (sessions, progress, learning curve, result) for the frontend.
     */
    default JsonNode refreshTraining(Training training) {
        return null;
    }

    default void stopTraining(Training training) {
        throw new IllegalStateException("this launcher cannot stop trainings");
    }

    default void pauseTraining(Training training) {
        throw new IllegalStateException("this launcher cannot pause trainings");
    }

    default void resumeTraining(Training training) {
        throw new IllegalStateException("this launcher cannot resume trainings");
    }

    default void scaleTraining(Training training, int actors) {
        throw new IllegalStateException("this launcher cannot change the actors of a training");
    }

    /** Video of the final policy, or null if there is none (yet). */
    default byte[] trainingVideo(Training training) {
        return null;
    }

    /** Last published policy (.npz), or null if there is none (yet). */
    default byte[] trainingModel(Training training) {
        return null;
    }
}
