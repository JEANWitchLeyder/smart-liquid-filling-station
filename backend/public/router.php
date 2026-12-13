<?php
declare(strict_types=1);
ini_set('pcre.jit', '0');
ini_set('display_errors', '0');
if (!preg_match('/^(127\.0\.0\.1|localhost)(:[0-9]{1,5})?$/Di', $_SERVER['HTTP_HOST'] ?? '')) {
    http_response_code(400);
    header('Content-Type: application/json; charset=utf-8');
    echo '{"error":{"code":"invalid_host","message":"Use the local loopback address","fields":{}}}';
    return true;
}
$path = parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH) ?: '/';
if ($path !== '/api' && !str_starts_with($path, '/api/')) {
    $dist = realpath(dirname(__DIR__, 2) . '/frontend/dist');
    if ($dist) {
        $candidate = realpath($dist . $path);
        if ($candidate && str_starts_with($candidate, $dist . DIRECTORY_SEPARATOR) && is_file($candidate)) {
            $type = match (pathinfo($candidate, PATHINFO_EXTENSION)) {
                'js' => 'application/javascript', 'css' => 'text/css', 'svg' => 'image/svg+xml',
                'png' => 'image/png', 'woff2' => 'font/woff2', default => 'application/octet-stream',
            };
            header("Content-Type: $type");
            readfile($candidate);
        } else {
            header('Content-Type: text/html; charset=utf-8');
            readfile($dist . '/index.html');
        }
    } else {
        header('Content-Type: text/html; charset=utf-8');
        readfile(__DIR__ . '/connection-check.html');
    }
    return true;
}

require dirname(__DIR__) . '/src/Database.php';
require dirname(__DIR__) . '/src/Api.php';
require dirname(__DIR__) . '/src/ComparisonApi.php';
$request = Api::uuid();
header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');
try {
    $db = new Database();
    $data = (new Api($db))->route($_SERVER['REQUEST_METHOD'], $path);
    echo json_encode(['data' => $data, 'meta' => ['request_id' => $request]], JSON_THROW_ON_ERROR);
} catch (Throwable $e) {
    if (isset($db) && $db->pdo->inTransaction()) {
        $db->pdo->rollBack();
    }
    if ($e instanceof ApiError) {
        http_response_code($e->status);
        $error = ['code' => $e->errorCode, 'message' => $e->getMessage(), 'fields' => (object)$e->fields];
    } else {
        $status = $e instanceof PDOException ? 503 : 500;
        http_response_code($status);
        error_log("Filling request $request: " . $e->getMessage());
        $error = ['code' => 'service_error', 'message' => 'A local service could not complete the request', 'fields' => (object)[]];
    }
    echo json_encode(['error' => $error, 'meta' => ['request_id' => $request]]);
}
