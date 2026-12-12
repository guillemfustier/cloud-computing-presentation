package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.Training;

import java.util.List;

public interface TrainingDAO {

    /**
     * Persiste el training (id SERIAL generado) enlazando el owner (usuario
     * del JWT) como referencia JPA.
     */
    void create(Training training, String owner);

    /** Trainings del usuario, ordenados por id. */
    List<Training> findByOwner(String owner);

    /** Devuelve el training o null. Sin filtro de owner: filtrar en el recurso. */
    Training findById(int id);

    /** Actualiza un training detached (status, reward...). */
    void update(Training training);
}
