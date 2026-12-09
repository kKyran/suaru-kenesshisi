package kz.suaru.config;

import jakarta.annotation.PostConstruct;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** Creates the schema and upgrades databases written by the earlier Python backend. */
@Component
public class DatabaseInitializer {

    private final JdbcTemplate jdbc;

    public DatabaseInitializer(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @PostConstruct
    public void initialize() {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS analyses (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL,
                    status TEXT NOT NULL, params TEXT NOT NULL, result TEXT, error TEXT)""");
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY, phone TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
                    password_hash TEXT NOT NULL, created_at REAL NOT NULL)""");
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
                    expires_at REAL NOT NULL)""");
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS throttle (
                    key TEXT PRIMARY KEY, count INTEGER NOT NULL, window_start REAL NOT NULL)""");
        boolean hasUserColumn = jdbc.queryForList("PRAGMA table_info(analyses)").stream()
                .anyMatch(column -> "user_id".equals(column.get("name")));
        if (!hasUserColumn) {
            jdbc.execute("ALTER TABLE analyses ADD COLUMN user_id TEXT");
        }
        jdbc.execute("CREATE INDEX IF NOT EXISTS idx_analyses_user ON analyses(user_id, created_at)");
        jdbc.update("UPDATE analyses SET status = 'failed', error = ? WHERE status = 'running'",
                "Сервер қайта қосылды. Есептеуді қайталаңыз.");
        jdbc.update("DELETE FROM sessions WHERE expires_at < ?", System.currentTimeMillis() / 1000.0);
    }
}
