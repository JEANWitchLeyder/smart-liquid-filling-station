<?php
declare(strict_types=1);
require dirname(__DIR__) . '/backend/src/Database.php';

$db = new Database();
$db->pdo->exec('CREATE TABLE IF NOT EXISTS schema_migrations (
    version VARCHAR(128) PRIMARY KEY, applied_at DATETIME(6) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4');
foreach (glob(dirname(__DIR__) . '/migrations/*.sql') as $path) {
    $version = basename($path);
    if (!$db->one('SELECT version FROM schema_migrations WHERE version=?', [$version])) {
        foreach (explode(';', file_get_contents($path)) as $statement) {
            if (trim($statement) !== '') {
                $db->pdo->exec($statement);
            }
        }
        $db->query('INSERT INTO schema_migrations VALUES (?,UTC_TIMESTAMP(6))', [$version]);
        echo "Applied $version\n";
    }
}
