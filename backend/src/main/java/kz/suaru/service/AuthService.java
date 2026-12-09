package kz.suaru.service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.HexFormat;
import java.util.List;
import java.util.UUID;
import kz.suaru.security.CurrentUser;
import kz.suaru.web.ApiException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

@Service
public class AuthService {

    public static final int SESSION_SECONDS = 30 * 24 * 3600;
    private static final int MIN_PASSWORD = 8;
    private static final int MAX_PASSWORD = 128;
    private static final int LOGIN_WINDOW = 900;
    private static final int LOGIN_LIMIT = 5;
    private static final int LOGIN_IP_LIMIT = 30;
    private static final int REGISTER_WINDOW = 3600;
    private static final int REGISTER_LIMIT = 10;

    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;
    private final PasswordEncoder encoder;
    private final String dummyHash;
    private final SecureRandom random = new SecureRandom();

    public AuthService(JdbcTemplate jdbc, TransactionTemplate transactions, PasswordEncoder encoder) {
        this.jdbc = jdbc;
        this.transactions = transactions;
        this.encoder = encoder;
        // Verified for unknown phones, so both login failures take similar time.
        this.dummyHash = encoder.encode(UUID.randomUUID().toString());
    }

    public record SignedIn(CurrentUser user, String token) {
    }

    private record StoredUser(String id, String name, String phone, String passwordHash) {
    }

    public SignedIn register(String rawName, String rawPhone, String password, String ip) {
        String name = rawName == null ? "" : rawName.strip();
        String phone = normalizePhone(rawPhone);
        if (name.isEmpty() || name.length() > 80) {
            throw new ApiException(422, "Атыңызды енгізіңіз.");
        }
        if (phone == null) {
            throw new ApiException(422, "Телефон нөмірін +7 7XX XXX XX XX пішімінде енгізіңіз.");
        }
        int length = password == null ? 0 : password.codePointCount(0, password.length());
        if (length < MIN_PASSWORD || length > MAX_PASSWORD) {
            throw new ApiException(422, "Құпиясөз " + MIN_PASSWORD + "–" + MAX_PASSWORD + " таңба болуы керек.");
        }
        String key = "register:" + ip;
        if (isLimited(key, REGISTER_LIMIT, REGISTER_WINDOW)) {
            throw new ApiException(429, "Тіркелу әрекеті тым көп. Кейінірек қайталаңыз.");
        }
        recordAttempt(key, REGISTER_WINDOW);

        String passwordHash = encoder.encode(password);
        String userId = UUID.randomUUID().toString().replace("-", "");
        String token = transactions.execute(status -> {
            Integer samePhone = jdbc.queryForObject("SELECT COUNT(*) FROM users WHERE phone = ?", Integer.class, phone);
            if (samePhone != null && samePhone > 0) {
                throw new ApiException(409, "Бұл нөмір тіркелген. Жүйеге кіріңіз.");
            }
            Integer users = jdbc.queryForObject("SELECT COUNT(*) FROM users", Integer.class);
            jdbc.update("INSERT INTO users (id, phone, name, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                    userId, phone, name, passwordHash, now());
            if (users != null && users == 0) {
                // Analyses saved before accounts existed belong to the first owner.
                jdbc.update("UPDATE analyses SET user_id = ? WHERE user_id IS NULL", userId);
            }
            return createSession(userId);
        });
        return new SignedIn(new CurrentUser(userId, name, phone), token);
    }

    public SignedIn login(String rawPhone, String password, String ip) {
        String phone = rawPhone == null ? null : normalizePhone(rawPhone);
        String ipKey = "login-ip:" + ip;
        String pairKey = "login:" + (phone == null ? "invalid" : phone) + ":" + ip;
        if (isLimited(pairKey, LOGIN_LIMIT, LOGIN_WINDOW) || isLimited(ipKey, LOGIN_IP_LIMIT, LOGIN_WINDOW)) {
            throw new ApiException(429, "Кіру әрекеті тым көп. 15 минуттан кейін қайталаңыз.");
        }
        StoredUser user = phone == null ? null : findByPhone(phone);
        String candidate = password == null ? "" : password;
        boolean withinLimit = candidate.codePointCount(0, candidate.length()) <= MAX_PASSWORD;
        boolean matches = encoder.matches(withinLimit ? candidate : "", user == null ? dummyHash : user.passwordHash());
        if (user == null || !withinLimit || !matches) {
            recordAttempt(pairKey, LOGIN_WINDOW);
            recordAttempt(ipKey, LOGIN_WINDOW);
            throw new ApiException(401, "Телефон немесе құпиясөз қате.");
        }
        jdbc.update("DELETE FROM throttle WHERE key = ?", pairKey);
        return new SignedIn(new CurrentUser(user.id(), user.name(), user.phone()), createSession(user.id()));
    }

    public void logout(String token) {
        if (token != null) {
            jdbc.update("DELETE FROM sessions WHERE token_hash = ?", tokenHash(token));
        }
    }

    public CurrentUser userForToken(String token) {
        List<CurrentUser> users = jdbc.query("""
                SELECT u.id, u.name, u.phone FROM sessions s JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ? AND s.expires_at > ?""",
                (row, index) -> new CurrentUser(row.getString("id"), row.getString("name"), row.getString("phone")),
                tokenHash(token), now());
        return users.isEmpty() ? null : users.get(0);
    }

    static String normalizePhone(String raw) {
        if (raw == null) {
            return null;
        }
        String value = raw.replaceAll("[\\s()\\-]", "");
        String national;
        if (value.startsWith("+7")) {
            national = value.substring(2);
        } else if (value.length() == 11 && (value.charAt(0) == '7' || value.charAt(0) == '8')) {
            national = value.substring(1);
        } else {
            return null;
        }
        return national.matches("7[0-9]{9}") ? "+7" + national : null;
    }

    private StoredUser findByPhone(String phone) {
        List<StoredUser> users = jdbc.query("SELECT id, name, phone, password_hash FROM users WHERE phone = ?",
                (row, index) -> new StoredUser(row.getString("id"), row.getString("name"),
                        row.getString("phone"), row.getString("password_hash")),
                phone);
        return users.isEmpty() ? null : users.get(0);
    }

    private String createSession(String userId) {
        byte[] bytes = new byte[32];
        random.nextBytes(bytes);
        String token = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        jdbc.update("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                tokenHash(token), userId, now() + SESSION_SECONDS);
        return token;
    }

    private boolean isLimited(String key, int limit, int window) {
        return jdbc.query("SELECT count, window_start FROM throttle WHERE key = ?",
                        (row, index) -> now() - row.getDouble("window_start") < window && row.getInt("count") >= limit,
                        key)
                .stream().findFirst().orElse(false);
    }

    private void recordAttempt(String key, int window) {
        double current = now();
        jdbc.update("""
                INSERT INTO throttle (key, count, window_start) VALUES (?, 1, ?)
                ON CONFLICT(key) DO UPDATE SET
                    count = CASE WHEN ? - window_start < ? THEN count + 1 ELSE 1 END,
                    window_start = CASE WHEN ? - window_start < ? THEN window_start ELSE ? END""",
                key, current, current, window, current, window, current);
    }

    private static double now() {
        return System.currentTimeMillis() / 1000.0;
    }

    private static String tokenHash(String token) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(token.getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
