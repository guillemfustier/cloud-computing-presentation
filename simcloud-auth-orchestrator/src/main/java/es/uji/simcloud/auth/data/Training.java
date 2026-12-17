package es.uji.simcloud.auth.data;

import com.fasterxml.jackson.annotation.JsonAutoDetect;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.NamedQuery;
import jakarta.persistence.Table;

import java.time.Instant;

/**
 * Trabajo de entrenamiento RL de SimCloud (plan del proyecto, seccion 4).
 * El id es SERIAL (lo asigna Postgres). El trabajo "vivo" es un contenedor
 * hermano rl-&lt;id&gt; que entrena en GPU y escribe el modelo en el volumen
 * compartido; aqui persiste su estado.
 */
@Entity
@Table(name = "trainings")
@NamedQuery(name = "Training.findByOwner",
        query = "select t from Training t where t.owner.username = :owner order by t.id")
@JsonAutoDetect(fieldVisibility = JsonAutoDetect.Visibility.ANY)
public class Training {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    public int id;

    /** FK owner -> users.username, como en el esquema SQL del plan. */
    @ManyToOne(optional = false)
    @JoinColumn(name = "owner", nullable = false)
    public User owner;

    /** PPO | SAC. */
    public String algorithm;

    /** Entorno de Gymnasium: diff_drive. */
    public String env;

    public int steps;

    /**
     * Legacy (podman): queued | running | done | failed. Via the orchestrator, its job status:
     * queued | running | evaluating | completed | paused | stopped | failed.
     */
    public String status;

    /** Id of the job in the orchestrator (job_...); null for trainings launched with podman. */
    public String orchestratorJobId;

    /** Actor sessions wanted (orchestrator jobs). */
    public Integer actors;

    /** Last success rate reported while training (0-1), or the final evaluation once completed. */
    public Double successRate;

    /** Why the job failed, as the orchestrator says. */
    public String error;

    /** Reward medio (el ultimo reportado); null hasta que hay progreso. */
    public Double reward;

    /** Ruta del .zip entrenado en el volumen compartido. */
    public String modelPath;

    public Instant createdAt;

    public Training() {
    }

    public Training(String algorithm, String env, int steps) {
        this.algorithm = algorithm;
        this.env = env;
        this.steps = steps;
        this.createdAt = Instant.now();
    }
}
