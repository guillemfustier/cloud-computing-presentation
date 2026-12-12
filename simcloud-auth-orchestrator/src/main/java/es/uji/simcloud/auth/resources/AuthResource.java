package es.uji.simcloud.auth.resources;

import es.uji.simcloud.auth.data.User;
import es.uji.simcloud.auth.services.UserDAO;
import io.quarkus.elytron.security.common.BcryptUtil;
import io.smallrye.jwt.build.Jwt;
import io.smallrye.jwt.build.JwtClaimsBuilder;
import io.quarkus.security.Authenticated;
import jakarta.annotation.security.PermitAll;
import jakarta.inject.Inject;
import jakarta.ws.rs.Consumes;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.POST;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.Produces;
import jakarta.ws.rs.core.MediaType;
import jakarta.ws.rs.core.Response;
import jakarta.ws.rs.core.UriBuilder;
import org.eclipse.microprofile.jwt.JsonWebToken;

import java.net.URI;
import java.time.Duration;
import java.util.Map;

/**
 * Microservicio de usuarios de SimCloud. REST stateless: el servidor no
 * guarda sesion; el cliente guarda el JWT y lo envia en cada peticion
 * (Authorization: Bearer <token>).
 */
@Path("/auth")
public class AuthResource {

    @Inject
    UserDAO dao;

    @Inject
    JsonWebToken jwt;

    /** Credenciales en el cuerpo JSON de register y login. */
    public static class Credentials {
        public String username;
        public String password;
    }

    @POST
    @Path("/register")
    @PermitAll
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    public Response register(Credentials credentials) {
        if (credentials.username == null || credentials.username.isBlank()
                || credentials.password == null || credentials.password.isBlank()) {
            return Response.status(Response.Status.BAD_REQUEST).build();
        }
        if (dao.findByUsername(credentials.username) != null) {
            return Response.status(Response.Status.CONFLICT).build();
        }
        User user = new User(credentials.username, credentials.password);
        dao.create(user);
        URI location = UriBuilder.fromResource(AuthResource.class)
                .path("/users/{username}")
                .build(credentials.username);
        return Response.created(location).entity(user).build();
    }

    @POST
    @Path("/login")
    @PermitAll
    @Consumes(MediaType.APPLICATION_JSON)
    @Produces(MediaType.APPLICATION_JSON)
    public Response login(Credentials credentials) {
        User user = dao.findByUsername(credentials.username);
        if (user == null
                || !BcryptUtil.matches(credentials.password, user.password)) {
            return Response.status(Response.Status.UNAUTHORIZED).build();
        }
        JwtClaimsBuilder claims = Jwt.issuer("https://simcloud.uji.es/auth")
                .upn(user.username)
                .groups("user");
        String token = claims.expiresIn(Duration.ofHours(24)).sign();
        return Response.ok(Map.of("token", token)).build();
    }

    /**
     * Endpoint protegido de ejemplo: asi es como deben protegerse los
     * recursos de sessions/trainings (filtrar por owner = jwt.getName()).
     */
    @GET
    @Path("/me")
    @Authenticated
    @Produces(MediaType.APPLICATION_JSON)
    public Response me() {
        return Response.ok(Map.of("username", jwt.getName())).build();
    }
}
