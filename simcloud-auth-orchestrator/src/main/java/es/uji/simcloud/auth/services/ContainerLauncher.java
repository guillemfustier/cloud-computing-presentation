package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.SimulationSession;

/**
 * Arranca y para las sesiones de simulacion. Implementaciones:
 * {@link PodmanLauncher} (servidor del lab: socket de podman montado, GPU),
 * {@link NoopLauncher} (portatil: no crea nada) y {@link OrchestratorLauncher}
 * (integracion con el orquestador del servidor, 90-SERVER del repo del
 * seminario, rama develop-server). Los recursos nunca eligen: inyectan
 * {@link RuntimeLauncher}, que decide en runtime con la propiedad
 * {@code simcloud.launcher=podman|noop|orchestrator}.
 */
public interface ContainerLauncher {

    /**
     * Crea la sesion: contenedor hermano selkies-&lt;id&gt; (podman) o sesion
     * remota en el orquestador ({@code POST /sessions} del contrato
     * openapi.yaml de 90-SERVER, que rellena orchestratorId y los datos de
     * acceso). Si falla lanza {@link IllegalStateException} y el recurso
     * responde 503.
     */
    void startSession(SimulationSession session, String owner);

    /** Para la sesion; tolerante si ya no existe (DELETE idempotente). */
    void stopSession(SimulationSession session);

    /**
     * Sincroniza el estado persistido con la realidad: el orquestador cambia
     * el status solo (running, stopping, stopped, failed, expiracion, idle).
     * No-op en podman/noop: alli el estado solo cambia por la propia API.
     */
    void refreshSession(SimulationSession session);

    /**
     * Enlace de un solo uso (2 min) para abrir el escritorio en el
     * navegador: {@code POST /sessions/{id}/access-token} del orquestador.
     * Null si el launcher no lo soporta (podman/noop: se entra con
     * url+password de la sesion).
     */
    DesktopLink desktopLink(SimulationSession session);

    /** Enlace de escritorio que emite el orquestador. */
    record DesktopLink(String url, String token, java.time.Instant expiresAt) {
    }
}
