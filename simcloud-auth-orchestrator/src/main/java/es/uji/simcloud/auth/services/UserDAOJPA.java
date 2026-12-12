package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.User;
import io.quarkus.elytron.security.common.BcryptUtil;
import jakarta.enterprise.context.ApplicationScoped;
import jakarta.inject.Inject;
import jakarta.persistence.EntityManager;
import jakarta.transaction.Transactional;

@ApplicationScoped
public class UserDAOJPA implements UserDAO {

    @Inject
    EntityManager em;

    @Override
    @Transactional
    public void create(User user) {
        user.password = BcryptUtil.bcryptHash(user.password);
        em.persist(user);
    }

    @Override
    public User findByUsername(String username) {
        return em.createNamedQuery("User.findByUsername", User.class)
                .setParameter("username", username)
                .getResultStream()
                .findFirst()
                .orElse(null);
    }
}
