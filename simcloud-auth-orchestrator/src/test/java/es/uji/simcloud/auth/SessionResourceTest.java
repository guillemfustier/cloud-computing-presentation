package es.uji.simcloud.auth;

import io.quarkus.test.junit.QuarkusTest;
import jakarta.ws.rs.core.MediaType;
import org.junit.jupiter.api.MethodOrderer;
import org.junit.jupiter.api.Order;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestMethodOrder;

import java.util.Map;

import static io.restassured.RestAssured.given;
import static org.hamcrest.MatcherAssert.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.hasItems;
import static org.hamcrest.Matchers.is;

/**
 * Tests del recurso /sessions. En test el launcher es noop, asi que no hace
 * falta GPU ni podman: se verifica la logica REST completa (JWT, calculo de
 * puertos, multi-tenancy, ciclo de vida) contra el Postgres de Dev Services.
 */
@QuarkusTest
@TestMethodOrder(MethodOrderer.OrderAnnotation.class)
class SessionResourceTest {

    private static final int BASE_WEB_PORT = 8081;
    private static final int BASE_ZENOH_PORT = 7448;

    /** Id de la primera sesion creada en los tests ordenados. */
    private static int firstId = -1;

    /** Registra (tolerante si ya existe de otra clase de tests) y loguea. */
    private String token(String username) {
        given()
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("username", username, "password", "secreto123"))
                .when().post("/auth/register");
        return given()
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("username", username, "password", "secreto123"))
                .when().post("/auth/login")
                .then().statusCode(200)
                .extract().path("token");
    }

    @Test
    @Order(1)
    void sessionsYWorldsSinTokenDan401() {
        given()
                .when().get("/sessions")
                .then().statusCode(401);
        given()
                .when().get("/worlds")
                .then().statusCode(401);
        given()
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("world", "diff_drive"))
                .when().post("/sessions")
                .then().statusCode(401);
    }

    @Test
    @Order(2)
    void worldsDevuelveLosMundosDeLaDemo() {
        String token = token("miquel");
        given()
                .header("Authorization", "Bearer " + token)
                .when().get("/worlds")
                .then().statusCode(200)
                .body("size()", is(5))
                .body("", hasItems("diff_drive", "sensors_demo", "shapes", "g1_mesa", "go2_parque"));
    }

    @Test
    @Order(3)
    void crearSesionDevuelve201ConPuertosYContrasenaDerivados() {
        String token = token("miquel");
        firstId = given()
                .header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("world", "diff_drive"))
                .when().post("/sessions")
                .then()
                .statusCode(201)
                .header("Location", containsString("/sessions/" + 0))
                .body("id", is(0))
                .body("world", is("diff_drive"))
                .body("status", is("running"))
                .body("webPort", is(BASE_WEB_PORT))
                .body("zenohPort", is(BASE_ZENOH_PORT))
                .body("url", is("https://localhost:" + BASE_WEB_PORT))
                .body("zenoh", is("tcp/localhost:" + BASE_ZENOH_PORT))
                .body("password", is("sjk005-seminar-user-0"))
                .extract().path("id");
        assertThat(firstId, is(0));
    }

    @Test
    @Order(4)
    void listarSoloDevuelveLasSesionesDelPropioUsuario() {
        String miquel = token("miquel");
        String ana = token("ana");

        given()
                .header("Authorization", "Bearer " + miquel)
                .when().get("/sessions")
                .then().statusCode(200)
                .body("size()", is(1))
                .body("[0].id", is(firstId))
                .body("[0].world", is("diff_drive"));

        // multi-tenancy: ana no ve las sesiones de miquel
        given()
                .header("Authorization", "Bearer " + ana)
                .when().get("/sessions")
                .then().statusCode(200)
                .body("size()", is(0));
    }

    @Test
    @Order(5)
    void elDetalleSoloEsVisibleParaElOwner() {
        String miquel = token("miquel");
        String ana = token("ana");

        given()
                .header("Authorization", "Bearer " + miquel)
                .when().get("/sessions/" + firstId)
                .then().statusCode(200)
                .body("id", is(firstId))
                .body("status", is("running"));

        given()
                .header("Authorization", "Bearer " + ana)
                .when().get("/sessions/" + firstId)
                .then().statusCode(404);

        given()
                .header("Authorization", "Bearer " + miquel)
                .when().get("/sessions/999")
                .then().statusCode(404);
    }

    @Test
    @Order(6)
    void crearConMundoInvalidoOSinMundoDa400() {
        String token = token("miquel");
        given()
                .header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("world", "mundo_inexistente"))
                .when().post("/sessions")
                .then().statusCode(400);
        given()
                .header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of())
                .when().post("/sessions")
                .then().statusCode(400);
    }

    @Test
    @Order(7)
    void laSegundaSesionAvanzaIdYPuertos() {
        String token = token("miquel");
        int secondId = given()
                .header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("world", "shapes"))
                .when().post("/sessions")
                .then()
                .statusCode(201)
                .body("id", is(firstId + 1))
                .body("webPort", is(BASE_WEB_PORT + 1))
                .body("zenohPort", is(BASE_ZENOH_PORT + 1))
                .extract().path("id");
        assertThat(secondId, is(firstId + 1));
    }

    @Test
    @Order(8)
    void borrarParaLaSesionYQuedaStoppedSoloParaElOwner() {
        String miquel = token("miquel");
        String ana = token("ana");

        // ana no puede borrar la sesion de miquel
        given()
                .header("Authorization", "Bearer " + ana)
                .when().delete("/sessions/" + firstId)
                .then().statusCode(404);

        given()
                .header("Authorization", "Bearer " + miquel)
                .when().delete("/sessions/" + firstId)
                .then().statusCode(204);

        // el registro queda con status stopped (el contenedor ya no existe)
        given()
                .header("Authorization", "Bearer " + miquel)
                .when().get("/sessions/" + firstId)
                .then().statusCode(200)
                .body("status", is("stopped"));

        // DELETE idempotente: el launcher tolera que el contenedor ya no exista
        given()
                .header("Authorization", "Bearer " + miquel)
                .when().delete("/sessions/" + firstId)
                .then().statusCode(204);
    }
}
