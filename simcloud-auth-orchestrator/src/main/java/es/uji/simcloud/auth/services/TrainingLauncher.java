package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.Training;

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
}
