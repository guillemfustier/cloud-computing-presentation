package es.uji.simcloud.auth.data;

import com.fasterxml.jackson.annotation.JsonAutoDetect;
import com.fasterxml.jackson.annotation.JsonIgnore;

import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.NamedQuery;
import jakarta.persistence.Table;

/**
 * Usuario de SimCloud. El username es la clave primaria; la password se
 * guarda como hash BCrypt y nunca se serializa a JSON.
 */
@Entity
@Table(name = "users")
@NamedQuery(name = "User.findByUsername",
        query = "select u from User u where u.username = :username")
@JsonAutoDetect(fieldVisibility = JsonAutoDetect.Visibility.ANY)
public class User {

    @Id
    public String username;

    @JsonIgnore
    public String password;

    public User() {
    }

    public User(String username, String password) {
        this.username = username;
        this.password = password;
    }
}
