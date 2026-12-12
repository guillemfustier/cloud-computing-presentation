package es.uji.simcloud.auth.data;

import com.fasterxml.jackson.annotation.JsonAutoDetect;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.NamedQuery;
import jakarta.persistence.Table;

import java.time.Instant;

/**
 * Sesion de simulacion de SimCloud: una tarjeta activa del dashboard. El id
 * es el numero de sesion (0, 1, 2...) y de el derivan los puertos y la
 * contrasena del escritorio Selkies. La sesion "viva" es un contenedor
 * hermano selkies-&lt;id&gt; que la API crea y para con podman; aqui solo
 * persiste su estado (plan del proyecto, seccion 4).
 */
@Entity
@Table(name = "sessions")
@NamedQuery(name = "SimulationSession.findByOwner",
        query = "select s from SimulationSession s where s.owner.username = :owner order by s.id")
@NamedQuery(name = "SimulationSession.findMaxId",
        query = "select max(s.id) from SimulationSession s")
@JsonAutoDetect(fieldVisibility = JsonAutoDetect.Visibility.ANY)
public class SimulationSession {

    @Id
    public int id;

    /** FK owner -> users.username, como en el esquema SQL del plan. */
    @ManyToOne(optional = false)
    @JoinColumn(name = "owner", nullable = false)
    public User owner;

    /** Mundo de Gazebo: diff_drive | sensors_demo | shapes | g1_mesa | go2_parque. */
    public String world;

    /** Puerto del escritorio web en el servidor: 8081 + id. */
    public int webPort;

    /** Puerto Zenoh (ROS 2) en el servidor: 7448 + id. */
    public int zenohPort;

    /** Contrasena del escritorio Selkies, generada por sesion. */
    public String password;

    /** running | stopped en podman/noop; vocabulario del orquestador si orchestratorId != null. */
    public String status;

    /**
     * Id de sesion en el orquestador (modo orchestrator), p. ej. ses_7f3a9c.
     * Null en podman/noop: alli el contenedor es el local selkies-&lt;id&gt;.
     */
    public String orchestratorId;

    /** URL base del escritorio segun el orquestador (tras su Traefik); null en podman/noop. */
    public String desktopUrl;

    /** Endpoint Zenoh del orquestador (tcp/host:41000+slot); null en podman/noop. */
    public String zenohEndpoint;

    /** Login Zenoh emitido por el orquestador (su zenoh pide usuario y password). */
    public String zenohUser;

    /** Password Zenoh aleatoria por sesion del orquestador. */
    public String zenohPassword;

    /** zenoh_config_override listo para exportar en el portatil del usuario. */
    public String zenohConfig;

    public Instant createdAt;

    public SimulationSession() {
    }
}
