package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.SimulationSession;
import es.uji.simcloud.auth.data.Training;
import jakarta.enterprise.context.ApplicationScoped;
import org.eclipse.microprofile.config.inject.ConfigProperty;
import org.jboss.logging.Logger;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.TimeUnit;

/**
 * Launcher real: reproduce con podman los scripts de la demo del seminario
 * (99-CODE-DEMO): run.sh para las sesiones selkies y el comando de
 * entrenamiento del plan (seccion 7). La API corre en un contenedor con el
 * socket de podman montado, asi que los contenedores que crea son hermanos
 * suyos (misma maquina, GPU del host via NVIDIA Container Toolkit).
 */
@ApplicationScoped
public class PodmanLauncher implements ContainerLauncher, TrainingLauncher {

    private static final Logger LOG = Logger.getLogger(PodmanLauncher.class);

    @ConfigProperty(name = "simcloud.sessions.image")
    String sessionImage;

    @ConfigProperty(name = "simcloud.sessions.public-host")
    String publicHost;

    @ConfigProperty(name = "simcloud.sessions.base-turn-port")
    int baseTurnPort;

    @ConfigProperty(name = "simcloud.sessions.relay-base-port")
    int relayBasePort;

    @ConfigProperty(name = "simcloud.sessions.relay-ports-per-session")
    int relayPortsPerSession;

    @ConfigProperty(name = "simcloud.trainings.image")
    String trainingImage;

    @ConfigProperty(name = "simcloud.trainings.models-dir")
    String modelsDir;

    @Override
    public void startSession(SimulationSession session, String owner) {
        // El owner no hace falta aqui: el contenedor se crea localmente
        // (la password del escritorio ya viene derivada en la sesion).
        int turn = baseTurnPort + session.id;
        int relayMin = relayBasePort + relayPortsPerSession * session.id;
        int relayMax = relayMin + relayPortsPerSession - 1;
        run(List.of(
                "podman", "run", "-d", "--rm",
                "--name", "selkies-" + session.id,
                "--gpus", "1", "--shm-size=2g", "--memory", "8g", "--cpus", "4",
                "-e", "TZ=Europe/Madrid",
                "-e", "PASSWD=" + session.password,
                "-e", "SELKIES_ENABLE_HTTPS=true",
                "-e", "DISPLAY_SIZEW=1600", "-e", "DISPLAY_SIZEH=900",
                "-e", "SELKIES_TURN_HOST=" + publicHost,
                "-e", "TURN_EXTERNAL_IP=" + publicHost,
                "-e", "SELKIES_TURN_PORT=" + turn,
                "-e", "SELKIES_TURN_PROTOCOL=tcp",
                "-e", "TURN_MIN_PORT=" + relayMin,
                "-e", "TURN_MAX_PORT=" + relayMax,
                // La imagen actual ignora WORLD (el mundo se elige dentro del
                // escritorio con `sim <world>`); la variable deja lista la
                // integracion del modulo de simulacion.
                "-e", "WORLD=" + session.world,
                "-p", session.webPort + ":8080",
                "-p", session.zenohPort + ":7447",
                "-p", turn + ":" + turn + "/tcp",
                "-p", turn + ":" + turn + "/udp",
                "-p", relayMin + "-" + relayMax + ":" + relayMin + "-" + relayMax + "/udp",
                sessionImage));
        LOG.infof("Contenedor selkies-%d arrancado (mundo %s, web %d, zenoh %d)",
                session.id, session.world, session.webPort, session.zenohPort);
    }

    @Override
    public void stopSession(SimulationSession session) {
        try {
            run(List.of("podman", "stop", "--time", "10", "selkies-" + session.id));
        } catch (IllegalStateException e) {
            // Ya no existe (crash o --rm tras un stop anterior): la sesion se
            // marca stopped igualmente; DELETE debe ser idempotente.
            LOG.warnf("podman stop selkies-%d fallo (ya no existe?): %s", session.id, e.getMessage());
        }
    }

    /** El contenedor local no cambia de estado solo: nada que refrescar. */
    @Override
    public void refreshSession(SimulationSession session) {
    }

    /** Sin orquestador no hay enlace de un solo uso: se entra con url+password. */
    @Override
    public DesktopLink desktopLink(SimulationSession session) {
        return null;
    }

    @Override
    public void startTraining(Training training) {
        run(List.of(
                "podman", "run", "-d", "--rm",
                "--name", "rl-" + training.id,
                "--gpus", "1",
                "-v", modelsDir + ":/models",
                trainingImage,
                "python", "train.py",
                "--algo", training.algorithm,
                "--env", training.env,
                "--steps", String.valueOf(training.steps),
                "--out", "/models/rl-" + training.id + ".zip"));
        LOG.infof("Contenedor rl-%d arrancado (%s sobre %s, %d pasos)",
                training.id, training.algorithm, training.env, training.steps);
    }

    @Override
    public boolean isRunning(int id) {
        try {
            String out = run(List.of("podman", "container", "inspect",
                    "--format", "{{.State.Running}}", "rl-" + id));
            return Boolean.parseBoolean(out.strip());
        } catch (IllegalStateException e) {
            // El contenedor ya no existe (--rm): termino o fallo.
            return false;
        }
    }

    /**
     * Ejecuta un comando y devuelve su salida; lanza IllegalStateException si
     * falla o cuelga.
     */
    private String run(List<String> command) {
        try {
            ProcessBuilder pb = new ProcessBuilder(command);
            pb.redirectErrorStream(true);
            Process process = pb.start();
            String output = new String(process.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
            if (!process.waitFor(30, TimeUnit.SECONDS)) {
                process.destroyForcibly();
                throw new IllegalStateException("timeout ejecutando: " + String.join(" ", command));
            }
            if (process.exitValue() != 0) {
                throw new IllegalStateException("exit " + process.exitValue() + ": " + output.strip());
            }
            return output;
        } catch (IOException e) {
            throw new IllegalStateException("no se pudo ejecutar podman (socket montado?): " + e.getMessage(), e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("interrumpido mientras esperaba a podman", e);
        }
    }
}
