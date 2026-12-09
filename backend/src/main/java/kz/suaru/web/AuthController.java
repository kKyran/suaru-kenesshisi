package kz.suaru.web;

import jakarta.servlet.http.HttpServletRequest;
import java.time.Duration;
import java.util.HashMap;
import java.util.Map;
import kz.suaru.config.AppProperties;
import kz.suaru.security.CurrentUser;
import kz.suaru.security.SessionCookieFilter;
import kz.suaru.service.AuthService;
import org.springframework.http.HttpHeaders;
import org.springframework.http.ResponseCookie;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.CookieValue;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/auth")
public class AuthController {

    public record RegisterRequest(String name, String phone, String password) {
    }

    public record LoginRequest(String phone, String password) {
    }

    private final AuthService auth;
    private final AppProperties properties;

    public AuthController(AuthService auth, AppProperties properties) {
        this.auth = auth;
        this.properties = properties;
    }

    @PostMapping("/register")
    public ResponseEntity<Map<String, Object>> register(@RequestBody RegisterRequest body, HttpServletRequest request) {
        AuthService.SignedIn signedIn = auth.register(body.name(), body.phone(), body.password(), request.getRemoteAddr());
        return ResponseEntity.status(201)
                .header(HttpHeaders.SET_COOKIE, cookie(signedIn.token(), Duration.ofSeconds(AuthService.SESSION_SECONDS)))
                .body(Map.of("user", publicUser(signedIn.user())));
    }

    @PostMapping("/login")
    public ResponseEntity<Map<String, Object>> login(@RequestBody LoginRequest body, HttpServletRequest request) {
        AuthService.SignedIn signedIn = auth.login(body.phone(), body.password(), request.getRemoteAddr());
        return ResponseEntity.ok()
                .header(HttpHeaders.SET_COOKIE, cookie(signedIn.token(), Duration.ofSeconds(AuthService.SESSION_SECONDS)))
                .body(Map.of("user", publicUser(signedIn.user())));
    }

    @PostMapping("/logout")
    public ResponseEntity<Void> logout(@CookieValue(name = SessionCookieFilter.COOKIE_NAME, required = false) String token) {
        auth.logout(token);
        return ResponseEntity.noContent().header(HttpHeaders.SET_COOKIE, cookie("", Duration.ZERO)).build();
    }

    @GetMapping("/me")
    public Map<String, Object> me(@CookieValue(name = SessionCookieFilter.COOKIE_NAME, required = false) String token) {
        CurrentUser user = token == null ? null : auth.userForToken(token);
        Map<String, Object> body = new HashMap<>();
        body.put("user", user == null ? null : publicUser(user));
        return body;
    }

    private String cookie(String value, Duration maxAge) {
        return ResponseCookie.from(SessionCookieFilter.COOKIE_NAME, value)
                .httpOnly(true)
                .sameSite("Lax")
                .secure(properties.cookieSecure())
                .path("/")
                .maxAge(maxAge)
                .build()
                .toString();
    }

    private static Map<String, String> publicUser(CurrentUser user) {
        return Map.of("name", user.name(), "phone", user.phone());
    }
}
