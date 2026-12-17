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
import static org.hamcrest.Matchers.greaterThan;
import static org.hamcrest.Matchers.is;

/**
 * Tests del recurso /trainings. Con el launcher noop el training queda
 * "running" para siempre (en memoria), asi que se puede verificar toda la
 * logica REST sin GPU ni podman.
 */
@QuarkusTest
@TestMethodOrder(MethodOrderer.OrderAnnotation.class)
class TrainingResourceTest {

    /** Id del primer training creado (SERIAL). */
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
    void trainingsSinTokenDan401() {
        given()
                .when().get("/trainings")
                .then().statusCode(401);
        given()
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("algorithm", "PPO", "env", "diff_drive", "steps", 20000))
                .when().post("/trainings")
                .then().statusCode(401);
    }

    @Test
    @Order(2)
    void lanzarTrainingDevuelve201Running() {
        String token = token("miquel");
        firstId = given()
                .header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("algorithm", "PPO", "env", "diff_drive", "steps", 20000))
                .when().post("/trainings")
                .then()
                .statusCode(201)
                .header("Location", containsString("/trainings/"))
                .body("algorithm", is("PPO"))
                .body("env", is("diff_drive"))
                .body("steps", is(20000))
                .body("status", is("running"))
                .extract().path("id");
        assertThat(firstId, greaterThan(0));
    }

    @Test
    @Order(3)
    void elDetalleRefrescaEstadoYQuedaRunning() {
        String token = token("miquel");
        given()
                .header("Authorization", "Bearer " + token)
                .when().get("/trainings/" + firstId)
                .then().statusCode(200)
                .body("id", is(firstId))
                .body("status", is("running"))
                .body("algorithm", is("PPO"));
    }

    @Test
    @Order(4)
    void listaYDetalleSoloDelPropioUsuario() {
        String miquel = token("miquel");
        String ana = token("ana");

        given()
                .header("Authorization", "Bearer " + miquel)
                .when().get("/trainings")
                .then().statusCode(200)
                .body("size()", is(1))
                .body("[0].id", is(firstId));

        given()
                .header("Authorization", "Bearer " + ana)
                .when().get("/trainings")
                .then().statusCode(200)
                .body("size()", is(0));

        given()
                .header("Authorization", "Bearer " + ana)
                .when().get("/trainings/" + firstId)
                .then().statusCode(404);
    }

    @Test
    @Order(5)
    void crearConParametrosInvalidosDa400() {
        String token = token("miquel");
        // algoritmo invalido
        given()
                .header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("algorithm", "DQN", "env", "diff_drive", "steps", 1000))
                .when().post("/trainings")
                .then().statusCode(400);
        // entorno invalido
        given()
                .header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("algorithm", "PPO", "env", "atari", "steps", 1000))
                .when().post("/trainings")
                .then().statusCode(400);
        // steps invalidos
        given()
                .header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("algorithm", "PPO", "env", "diff_drive", "steps", 0))
                .when().post("/trainings")
                .then().statusCode(400);
        given()
                .header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("algorithm", "PPO", "env", "diff_drive"))
                .when().post("/trainings")
                .then().statusCode(400);
    }

    @Test
    @Order(6)
    void elModeloSinEntrenarDa404() {
        String miquel = token("miquel");
        String ana = token("ana");

        given()
                .header("Authorization", "Bearer " + ana)
                .when().get("/trainings/" + firstId + "/model")
                .then().statusCode(404);

        given()
                .header("Authorization", "Bearer " + miquel)
                .when().get("/trainings/" + firstId + "/model")
                .then().statusCode(404); // noop: nunca escribe rl-<id>.zip
    }

    @Test
    @Order(7)
    void elSegundoTrainingAvanzaElId() {
        String token = token("miquel");
        int secondId = given()
                .header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("algorithm", "SAC", "env", "diff_drive", "steps", 5000))
                .when().post("/trainings")
                .then()
                .statusCode(201)
                .body("algorithm", is("SAC"))
                .extract().path("id");
        assertThat(secondId, is(firstId + 1));
    }

    @Test
    @Order(8)
    void pausarReanudarEscalarYParar() {
        String token = token("miquel");
        String ana = token("ana");
        String base = "/trainings/" + firstId;

        given().header("Authorization", "Bearer " + ana)
                .when().post(base + "/pause")
                .then().statusCode(404); // no es suyo

        given().header("Authorization", "Bearer " + token)
                .when().post(base + "/pause")
                .then().statusCode(200).body("status", is("paused"));
        given().header("Authorization", "Bearer " + token)
                .when().post(base + "/pause")
                .then().statusCode(409); // ya estaba pausado
        given().header("Authorization", "Bearer " + token)
                .when().post(base + "/resume")
                .then().statusCode(200).body("status", is("running"));

        given().header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("actors", 6))
                .when().patch(base)
                .then().statusCode(200).body("actors", is(6));
        given().header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("actors", 0))
                .when().patch(base)
                .then().statusCode(400);

        given().header("Authorization", "Bearer " + token)
                .when().delete(base)
                .then().statusCode(200).body("status", is("stopped"));
    }

    @Test
    @Order(9)
    void sinVideoDa404() {
        String token = token("miquel");
        given().header("Authorization", "Bearer " + token)
                .when().get("/trainings/" + firstId + "/video")
                .then().statusCode(404);
    }

    @Test
    @Order(10)
    void actoresInvalidosDan400() {
        String token = token("miquel");
        given().header("Authorization", "Bearer " + token)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("algorithm", "PPO", "env", "diff_drive", "steps", 1000, "actors", 0))
                .when().post("/trainings")
                .then().statusCode(400);
    }
}
