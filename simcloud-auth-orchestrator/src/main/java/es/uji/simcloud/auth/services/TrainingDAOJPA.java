package es.uji.simcloud.auth.services;

import es.uji.simcloud.auth.data.Training;
import es.uji.simcloud.auth.data.User;
import jakarta.enterprise.context.ApplicationScoped;
import jakarta.inject.Inject;
import jakarta.persistence.EntityManager;
import jakarta.transaction.Transactional;

import java.util.List;

@ApplicationScoped
public class TrainingDAOJPA implements TrainingDAO {

    @Inject
    EntityManager em;

    @Override
    @Transactional
    public void create(Training training, String owner) {
        training.owner = em.getReference(User.class, owner);
        em.persist(training);
    }

    @Override
    public List<Training> findByOwner(String owner) {
        return em.createNamedQuery("Training.findByOwner", Training.class)
                .setParameter("owner", owner)
                .getResultList();
    }

    @Override
    public Training findById(int id) {
        return em.find(Training.class, id);
    }

    @Override
    @Transactional
    public void update(Training training) {
        em.merge(training);
    }
}
