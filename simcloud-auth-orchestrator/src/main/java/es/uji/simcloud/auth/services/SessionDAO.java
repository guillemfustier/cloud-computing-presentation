package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.SimulationSession;

import java.util.List;

public interface SessionDAO {

    /**
     * Persiste la sesion enlazando el owner (el usuario del JWT) como
     * referencia JPA: FK owner -> users.username.
     */
    void create(SimulationSession session, String owner);

    /** Sesiones del usuario, ordenadas por id. */
    List<SimulationSession> findByOwner(String owner);

    /** Devuelve la sesion o null. Sin filtro de owner: filtrar en el recurso. */
    SimulationSession findById(int id);

    /** Siguiente id libre: maximo + 1 (las sesiones se numeran 0, 1, 2...). */
    int nextId();

    /** Actualiza una sesion detached (por ejemplo status=stopped tras DELETE). */
    void update(SimulationSession session);
}
