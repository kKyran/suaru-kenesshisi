package kz.suaru.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.nio.file.Path;
import kz.suaru.config.DatabaseInitializer;
import kz.suaru.web.ApiException;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.transaction.support.TransactionTemplate;

class AuthServiceTest {

    @TempDir
    Path dir;

    private AuthService auth;

    @BeforeEach
    void setUp() {
        DriverManagerDataSource dataSource = new DriverManagerDataSource("jdbc:sqlite:" + dir.resolve("test.db"));
        JdbcTemplate jdbc = new JdbcTemplate(dataSource);
        new DatabaseInitializer(jdbc).initialize();
        auth = new AuthService(jdbc, new TransactionTemplate(new DataSourceTransactionManager(dataSource)),
                new BCryptPasswordEncoder(4));
    }

    @Test
    void normalizesKazakhMobileNumbers() {
        assertEquals("+77011234567", AuthService.normalizePhone("+7 701 123 45 67"));
        assertEquals("+77011234567", AuthService.normalizePhone("8 (701) 123-45-67"));
        assertEquals("+77011234567", AuthService.normalizePhone("77011234567"));
        assertNull(AuthService.normalizePhone("+7 495 123 45 67"));
        assertNull(AuthService.normalizePhone("12345"));
        assertNull(AuthService.normalizePhone(null));
    }

    @Test
    void registerLoginAndLogout() {
        AuthService.SignedIn registered = auth.register("Асқар", "+7 701 123 45 67", "secret-pass", "ip1");
        assertEquals("Асқар", auth.userForToken(registered.token()).name());

        AuthService.SignedIn loggedIn = auth.login("87011234567", "secret-pass", "ip1");
        assertEquals(registered.user().id(), loggedIn.user().id());

        auth.logout(loggedIn.token());
        assertNull(auth.userForToken(loggedIn.token()));
        assertNotNull(auth.userForToken(registered.token()));
    }

    @Test
    void rejectsDuplicatesAndBadInput() {
        auth.register("Асқар", "+77011234567", "secret-pass", "ip1");
        assertEquals(409, assertThrows(ApiException.class,
                () -> auth.register("Басқа", "87011234567", "secret-pass", "ip1")).status());
        assertEquals(422, assertThrows(ApiException.class,
                () -> auth.register("Асқар", "+77021234567", "short", "ip1")).status());
        assertEquals(422, assertThrows(ApiException.class,
                () -> auth.register(" ", "+77021234567", "secret-pass", "ip1")).status());
    }

    @Test
    void wrongPasswordIsThrottled() {
        auth.register("Асқар", "+77011234567", "secret-pass", "ip1");
        for (int i = 0; i < 5; i++) {
            assertEquals(401, assertThrows(ApiException.class,
                    () -> auth.login("+77011234567", "wrong-pass", "ip1")).status());
        }
        // Even the right password is refused until the window passes.
        assertEquals(429, assertThrows(ApiException.class,
                () -> auth.login("+77011234567", "secret-pass", "ip1")).status());
        // Another address is not affected.
        assertNotNull(auth.login("+77011234567", "secret-pass", "ip2").token());
    }
}
