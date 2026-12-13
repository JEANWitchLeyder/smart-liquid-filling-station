<?php
declare(strict_types=1);

final class Settings
{
    public static function get(string $key, ?string $default = null): string
    {
        $environment = getenv($key);
        if ($environment !== false) {
            return $environment;
        }
        static $local = null;
        $local ??= is_file(dirname(__DIR__, 2) . '/.env')
            ? parse_ini_file(dirname(__DIR__, 2) . '/.env', false, INI_SCANNER_RAW) : [];
        return $local[$key] ?? $default ?? throw new RuntimeException('Missing local setting');
    }
}

final class Database
{
    public readonly PDO $pdo;

    public function __construct()
    {
        $host = Settings::get('FILLING_DB_HOST', '127.0.0.1');
        $port = Settings::get('FILLING_DB_PORT', '13306');
        $name = Settings::get('FILLING_DB_NAME', 'filling_lab');
        $this->pdo = new PDO("mysql:host=$host;port=$port;dbname=$name;charset=utf8mb4",
            Settings::get('FILLING_DB_USER', 'filling_app'), Settings::get('FILLING_DB_PASSWORD'), [
                PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
                PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
                PDO::ATTR_EMULATE_PREPARES => false,
                PDO::ATTR_TIMEOUT => 2,
            ]);
        $this->pdo->exec("SET time_zone = '+00:00'");
    }

    public function query(string $sql, array $args = []): PDOStatement
    {
        $stmt = $this->pdo->prepare($sql);
        foreach (array_values($args) as $i => $value) {
            $type = match (true) {
                is_int($value) => PDO::PARAM_INT,
                $value === null => PDO::PARAM_NULL,
                default => PDO::PARAM_STR
            };
            $stmt->bindValue($i + 1, $value, $type);
        }
        $stmt->execute();
        return $stmt;
    }

    public function one(string $sql, array $args = []): ?array
    {
        return $this->query($sql, $args)->fetch() ?: null;
    }
}
