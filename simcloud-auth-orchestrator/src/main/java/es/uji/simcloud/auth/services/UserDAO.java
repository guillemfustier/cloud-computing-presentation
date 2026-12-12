package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.User;

public interface UserDAO {

    /**
     * Persiste un usuario nuevo. La password llega en claro y se guarda
     * como hash BCrypt.
     */
    void create(User user);

    /** Devuelve el usuario o null si no existe. */
    User findByUsername(String username);
}
