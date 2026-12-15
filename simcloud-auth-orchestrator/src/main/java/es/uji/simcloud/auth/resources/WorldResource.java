package es.uji.simcloud.auth.resources;

import io.quarkus.security.Authenticated;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.Produces;
import jakarta.ws.rs.core.MediaType;
import org.eclipse.microprofile.config.inject.ConfigProperty;

import java.util.List;

/**
 * Mundos de simulacion disponibles: las tarjetas del dashboard. Requiere
 * estar logueado como el resto de recursos de la plataforma.
 */
@Path("/worlds")
@Authenticated
public class WorldResource {

    @ConfigProperty(name = "simcloud.sessions.worlds")
    List<String> worlds;

    @GET
    @Produces(MediaType.APPLICATION_JSON)
    public List<String> list() {
        return worlds;
    }
}
