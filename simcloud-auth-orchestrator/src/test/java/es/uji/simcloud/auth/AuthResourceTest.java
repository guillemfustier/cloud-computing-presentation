package es.uji.simcloud.auth;

import io.quarkus.test.junit.QuarkusTest;
import jakarta.ws.rs.core.MediaType;
import org.junit.jupiter.api.MethodOrderer;
import org.junit.jupiter.api.Order;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestMethodOrder;

import java.util.Map;

import static io.restassured.RestAssured.given;
import static org.hamcrest.Matchers.*;

/**
 * Tests del microservicio de usuarios. Usa Dev Services (Postgres en
 * contenedor) como en los labs del curso.
 */
@QuarkusTest
@TestMethodOrder(MethodOrderer.OrderAnnotation.class)
class AuthResourceTest {

    private static final String REGISTER = """
            {"username": "miquel", "password": "secreto123"}""";

    @Test
    @Order(1)
    void registerCreaUsuarioCon201() {
        given()
                .contentType(MediaType.APPLICATION_JSON)
                .body(REGISTER)
                .when().post("/auth/register")
                .then()
                .statusCode(201)
                .header("Location", containsString("/auth/users/miquel"))
                .body("username", is("miquel"))
                .body("size()", is(1)); // la password no viaja en el JSON
    }

    @Test
    @Order(2)
    void registerDuplicadoDa409() {
        given()
                .contentType(MediaType.APPLICATION_JSON)
                .body(REGISTER)
                .when().post("/auth/register")
                .then()
                .statusCode(409);
    }

    @Test
    @Order(3)
    void loginValidoDevuelveJWT() {
        given()
                .contentType(MediaType.APPLICATION_JSON)
                .body(REGISTER)
                .when().post("/auth/login")
                .then()
                .statusCode(200)
                .body("token", not(emptyString()));
    }

    @Test
    @Order(4)
    void loginConPasswordMalaDa401() {
        given()
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("username", "miquel", "password", "incorrecta"))
                .when().post("/auth/login")
                .then()
                .statusCode(401);
    }

    @Test
    @Order(5)
    void meConTokenDevuelveUsuario() {
        String token = given()
                .contentType(MediaType.APPLICATION_JSON)
                .body(REGISTER)
                .post("/auth/login")
                .then().extract().path("token");

        given()
                .header("Authorization", "Bearer " + token)
                .when().get("/auth/me")
                .then()
                .statusCode(200)
                .body("username", is("miquel"));
    }

    @Test
    @Order(6)
    void meSinTokenDa401() {
        given()
                .when().get("/auth/me")
                .then()
                .statusCode(401);
    }
}
