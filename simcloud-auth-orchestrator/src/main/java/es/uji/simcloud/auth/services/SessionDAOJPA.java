package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.SimulationSession;
import es.uji.simcloud.auth.data.User;
import jakarta.enterprise.context.ApplicationScoped;
import jakarta.inject.Inject;
import jakarta.persistence.EntityManager;
import jakarta.transaction.Transactional;

import java.util.List;

@ApplicationScoped
public class SessionDAOJPA implements SessionDAO {

    @Inject
    EntityManager em;

    @Override
    @Transactional
    public void create(SimulationSession session, String owner) {
        session.owner = em.getReference(User.class, owner);
        em.persist(session);
    }

    @Override
    public List<SimulationSession> findByOwner(String owner) {
        return em.createNamedQuery("SimulationSession.findByOwner", SimulationSession.class)
                .setParameter("owner", owner)
                .getResultList();
    }

    @Override
    public SimulationSession findById(int id) {
        return em.find(SimulationSession.class, id);
    }

    @Override
    public int nextId() {
        Integer max = em.createNamedQuery("SimulationSession.findMaxId", Integer.class)
                .getSingleResult();
        return max == null ? 0 : max + 1;
    }

    @Override
    @Transactional
    public void update(SimulationSession session) {
        em.merge(session);
    }
}
