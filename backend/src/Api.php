<?php
declare(strict_types=1);

final class ApiError extends RuntimeException
{
    public function __construct(public int $status, public string $errorCode, string $message, public array $fields = [])
    {
        parent::__construct($message);
    }
}

final class Api
{
    private const STATION = 'station-01';
    private const MODES = ['timer', 'fixed', 'adaptive', 'ml'];
    private const SCENARIOS = [
        'nominal' => 'Nominal',
        'flow_shift' => 'Flow shift after two fills',
        'delayed_noisy' => 'Delayed and noisy (outside training range)',
        'fault_demo' => 'Fault demonstration',
    ];
    private const FILL_COLUMNS = 'f.id,f.job_id,f.ordinal,f.status,f.target_g,f.cutoff_g,
        f.settled_sensor_g,f.reference_net_g,f.error_g,f.within_tolerance,f.fill_duration_s,
        f.cycle_duration_s,f.fault_code,f.model_id,f.model_fallback,f.origin,f.started_at,f.finished_at,j.mode';
    private const DATE_COLUMNS = ['started_at', 'finished_at', 'last_seen_at', 'created_at',
        'expires_at', 'sent_at', 'acked_at', 'completed_at', 'received_at', 'seen_at', 'updated_at', 'acknowledged_at'];

    public function __construct(private Database $db)
    {
    }

    public static function uuid(): string
    {
        $bytes = random_bytes(16);
        $bytes[6] = chr((ord($bytes[6]) & 15) | 64);
        $bytes[8] = chr((ord($bytes[8]) & 63) | 128);
        return vsprintf('%s%s-%s-%s-%s-%s%s%s', str_split(bin2hex($bytes), 4));
    }

    public static function shape(?array $row): array
    {
        if ($row === null) {
            throw new ApiError(404, 'not_found', 'Record not found');
        }
        foreach ($row as $key => $value) {
            if ($value === null) {
                continue;
            }
            if (str_ends_with($key, '_json')) {
                unset($row[$key]);
                $row[substr($key, 0, -5)] = json_decode($value, true, 512, JSON_THROW_ON_ERROR);
            } elseif (in_array($key, self::DATE_COLUMNS, true)) {
                $row[$key] = str_replace(' ', 'T', $value) . 'Z';
            }
        }
        return $row;
    }

    private static function json(array $data): string
    {
        return json_encode($data, JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES);
    }

    private static function validUuid(mixed $value): bool
    {
        return is_string($value) &&
            preg_match('/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/D', $value) === 1;
    }

    public static function number(mixed $value, float $min, float $max): bool
    {
        return (is_int($value) || is_float($value)) && is_finite((float)$value) && $value >= $min && $value <= $max;
    }

    private function request(): array
    {
        $expectedOrigin = 'http://' . ($_SERVER['HTTP_HOST'] ?? '');
        $origin = $_SERVER['HTTP_ORIGIN'] ?? $expectedOrigin;
        if ($origin !== $expectedOrigin || ($_SERVER['HTTP_SEC_FETCH_SITE'] ?? '') === 'cross-site'
            || !hash_equals(Settings::get('FILLING_API_TOKEN'), $_SERVER['HTTP_X_FILLING_TOKEN'] ?? '')) {
            throw new ApiError(403, 'forbidden', 'Control actions require a same-origin token');
        }
        $body = file_get_contents('php://input', false, null, 0, 65537);
        if (strlen($body) > 65536) {
            throw new ApiError(400, 'oversize', 'Request exceeds 64 KiB');
        }
        try {
            $parsed = json_decode($body, false, 32, JSON_THROW_ON_ERROR);
        } catch (JsonException) {
            throw new ApiError(400, 'malformed_json', 'Expected a JSON object');
        }
        if (!is_object($parsed)) {
            throw new ApiError(400, 'malformed_json', 'Expected a JSON object');
        }
        return (array)$parsed;
    }

    private function lockedStation(): array
    {
        return $this->db->one("SELECT *, (online=1 AND last_seen_at >=
            TIMESTAMPADD(SECOND,-3,UTC_TIMESTAMP(6))) AS fresh FROM stations WHERE id=? FOR UPDATE", [self::STATION]);
    }

    private function station(): array
    {
        $row = $this->db->one("SELECT s.id,s.state,s.online,s.active_job_id,s.boot_id,s.last_seen_at,
             s.revision,s.payload_json,j.mode,j.model_id,j.target_g,j.tolerance_g,j.batch_size,j.status AS job_status,
             JSON_UNQUOTE(JSON_EXTRACT(j.scenario_json,'$.id')) AS scenario_id,
             (SELECT COUNT(*) FROM fills f WHERE f.job_id=s.active_job_id AND f.status='completed') AS completed_count,
             (SELECT MAX(id) FROM browser_events) AS event_id
             FROM stations s LEFT JOIN jobs j ON j.id=s.active_job_id WHERE s.id=?", [self::STATION]);
        $station = self::shape($row);
        $station['origin'] = 'simulation';
        return $station;
    }

    private function addCommand(string $job, string $action, array $parameters): string
    {
        $id = self::uuid();
        $params = $parameters === [] ? '{}' : self::json($parameters);
        $this->db->query("INSERT INTO commands(id,job_id,action,payload_json,status,expires_at,created_at)
            VALUES (?,?,?,?,'pending',TIMESTAMPADD(SECOND,10,UTC_TIMESTAMP(6)),UTC_TIMESTAMP(6))",
            [$id, $job, $action, $params]);
        return $id;
    }

    private function createJob(array $input): array
    {
        $target = $input['target_g'] ?? null;
        $size = $input['batch_size'] ?? null;
        $mode = $input['controller'] ?? null;
        $scenario = $input['scenario_id'] ?? null;
        $model = $mode === 'ml' ? ($input['model_id'] ?? null) : null;
        $fields = [];
        if (!self::number($target, 20, 200) || abs($target - round($target, 2)) > 1e-8) {
            $fields['target_g'] = 'Enter 20 to 200 g with at most two decimal places.';
        }
        if (!is_int($size) || $size < 1 || $size > 100) {
            $fields['batch_size'] = 'Enter an integer from 1 through 100.';
        }
        if (!in_array($mode, self::MODES, true)) {
            $fields['controller'] = 'Select a listed controller.';
        }
        if (!is_string($scenario) || !isset(self::SCENARIOS[$scenario])) {
            $fields['scenario_id'] = 'Select a listed scenario.';
        }
        if ($mode === 'ml' && (!is_string($model) || !preg_match('/^ml-[a-f0-9]{24}$/D', $model)
            || !$this->db->one('SELECT id FROM models WHERE id=?', [$model]))) {
            $fields['model_id'] = 'Select a registered model.';
        }
        if ($fields) {
            throw new ApiError(422, 'validation', 'Check the configuration', $fields);
        }
        $this->db->pdo->beginTransaction();
        $current = $this->lockedStation();
        if (!$current['fresh']) {
            throw new ApiError(503, 'stale_station', 'Station data is stale. Check MQTT and the worker.');
        }
        $reported = json_decode($current['payload_json'] ?? '{}', true);
        if ($current['active_job_id'] || ($reported['active_job_id'] ?? null) || $current['state'] === 'FAULT') {
            throw new ApiError(409, 'station_busy', 'The station is busy or has a fault to reset.');
        }
        $job = self::uuid();
        $seed = random_int(1, 9007199254740991);
        $hash = hash('sha256', self::json([number_format($target, 2, '.', ''), $mode, $scenario, $size, $seed, $model]));
        $parameters = ['target_g' => $target, 'controller' => $mode, 'scenario_id' => $scenario,
            'batch_size' => $size, 'seed' => $seed, 'model_id' => $model, 'config_hash' => $hash];
        $this->db->query("INSERT INTO jobs(id,station_id,status,mode,target_g,tolerance_g,batch_size,
            scenario_json,seed,config_hash,model_id,created_at)
            VALUES (?,?,'queued',?,?,1,?,?,?,?,?,UTC_TIMESTAMP(6))",
            [$job, self::STATION, $mode, $target, $size, self::json(['id' => $scenario]), $seed, $hash, $model]);
        $command = $this->addCommand($job, 'start_batch', $parameters);
        $this->db->query('UPDATE stations SET active_job_id=? WHERE id=?', [$job, self::STATION]);
        $this->db->pdo->commit();
        return ['job_id' => $job, 'command_id' => $command];
    }

    private function createCommand(string $job, array $input): array
    {
        $action = $input['action'] ?? '';
        if (!in_array($action, ['stop_after_current', 'abort', 'reset_fault', 'inject_fault', 'pause', 'resume', 'speed'], true)) {
            throw new ApiError(422, 'invalid_action', 'Choose a supported action');
        }
        $params = [];
        if ($action === 'speed') {
            $speed = $input['speed'] ?? null;
            if (!self::number($speed, 0.5, 2) || !in_array((float)$speed, [0.5, 1.0, 2.0], true)) {
                throw new ApiError(422, 'invalid_speed', 'Choose 0.5×, 1× or 2×.');
            }
            $params = ['speed' => $speed];
        }
        if ($action === 'inject_fault') {
            $fault = $input['fault'] ?? null;
            $duration = $input['duration_s'] ?? null;
            if (!in_array($fault, ['no_flow', 'sensor_timeout', 'settle_timeout', 'partial_clog', 'noise_burst'], true) || !self::number($duration, 1, 30)) {
                throw new ApiError(422, 'invalid_fault', 'Choose a supported fault and a duration from 1 to 30 s');
            }
            $params = ['fault' => $fault, 'duration_s' => $duration];
        }
        $this->db->pdo->beginTransaction();
        $station = $this->lockedStation();
        $record = self::shape($this->db->one('SELECT status, scenario_json FROM jobs WHERE id=? AND source=?', [$job, 'live']));
        if (!$station['fresh']) {
            throw new ApiError(503, 'stale_station', 'The worker is unreachable. Remote abort cannot be guaranteed.');
        }
        if ($action === 'reset_fault') {
            $payload = json_decode($station['payload_json'] ?? '{}', true);
            if ($station['state'] !== 'FAULT' || ($payload['fault_job_id'] ?? null) !== $job || $station['active_job_id']) {
                throw new ApiError(409, 'no_fault', 'There is no matching stationary fault');
            }
        } elseif ($station['active_job_id'] !== $job || $record['status'] !== 'running') {
            throw new ApiError(409, 'inactive_job', 'The job is not active');
        }
        if ($action === 'inject_fault' && $record['scenario']['id'] !== 'fault_demo') {
            throw new ApiError(422, 'wrong_scenario', 'Use the fault demonstration scenario');
        }
        if ($this->db->one("SELECT id FROM commands WHERE job_id=? AND action=?
            AND status IN ('pending','sent','accepted') LIMIT 1", [$job, $action])) {
            throw new ApiError(409, 'command_pending', 'This command is already awaiting the worker');
        }
        $command = $this->addCommand($job, $action, $params);
        $this->db->pdo->commit();
        return ['command_id' => $command];
    }

    private function job(string $id): array
    {
        $row = $this->db->one('SELECT j.*, (SELECT COUNT(*) FROM fills WHERE job_id=j.id) AS recorded_count,
            (SELECT COUNT(*) FROM fills WHERE job_id=j.id AND status=\'completed\') AS completed_count
            FROM jobs j WHERE j.id=?', [$id]);
        return self::shape($row);
    }

    private function fillQuery(?string $cursor): array
    {
        $filters = ["j.source='live'"];
        $args = [];
        $job = $_GET['job_id'] ?? null;
        $mode = $_GET['mode'] ?? null;
        $status = $_GET['status'] ?? null;
        foreach ([
            [$job, self::validUuid($job), 'f.job_id=?', 'job ID'],
            [$mode, in_array($mode, self::MODES, true), 'j.mode=?', 'controller'],
            [$status, in_array($status, ['completed', 'fault', 'aborted', 'interrupted'], true), 'f.status=?', 'fill status'],
        ] as [$value, $valid, $filter, $label]) {
            if ($value !== null && $value !== '') {
                if (!$valid) {
                    throw new ApiError(422, 'invalid_filter', "Invalid $label");
                }
                $filters[] = $filter;
                $args[] = $value;
            }
        }
        if ($cursor !== null) {
            if (!self::validUuid($cursor)) {
                throw new ApiError(422, 'invalid_cursor', 'Invalid history cursor');
            }
            $r = self::shape($this->db->one('SELECT finished_at FROM fills WHERE id=?', [$cursor]));
            $date = substr(str_replace('T', ' ', $r['finished_at']), 0, -1);
            $filters[] = '(f.finished_at < ? OR (f.finished_at = ? AND f.id < ?))';
            array_push($args, $date, $date, $cursor);
        }
        return ['SELECT ' . self::FILL_COLUMNS . ' FROM fills f JOIN jobs j ON j.id=f.job_id WHERE '
            . implode(' AND ', $filters) . ' ORDER BY f.finished_at DESC,f.id DESC LIMIT ?', $args];
    }

    private function fills(): array
    {
        $limit = self::integer($_GET['limit'] ?? '30', 1, 100);
        $cursor = $_GET['cursor'] ?? null;
        if ($cursor !== null && !is_string($cursor)) {
            throw new ApiError(422, 'invalid_cursor', 'Invalid history cursor');
        }
        [$sql, $args] = $this->fillQuery($cursor);
        $rows = $this->db->query($sql, [...$args, $limit + 1])->fetchAll();
        $next = null;
        if (count($rows) > $limit) {
            array_pop($rows);
            $next = $rows[count($rows) - 1]['id'];
        }
        return ['items' => array_map(self::shape(...), $rows), 'next_cursor' => $next];
    }

    private static function integer(mixed $value, int $min, int $max): int
    {
        if ((!is_string($value) && !is_int($value)) || !ctype_digit((string)$value)
            || (int)$value < $min || (int)$value > $max) {
            throw new ApiError(422, 'invalid_integer', 'Invalid page parameter');
        }
        return (int)$value;
    }

    private function streamCsv(): never
    {
        [$sql, $args] = $this->fillQuery(null);
        header('Content-Type: text/csv; charset=utf-8');
        header('Content-Disposition: attachment; filename="simulated-fill-history.csv"');
        $out = fopen('php://output', 'w');
        $columns = ['origin','id','job_id','mode','ordinal','status','target_g','cutoff_g','settled_sensor_g',
            'reference_net_g','error_g','within_tolerance','fill_duration_s','cycle_duration_s','fault_code',
            'model_id','model_fallback','started_at','finished_at'];
        fputcsv($out, $columns, ',', '"', '');
        $cursor = null;
        do {
            [$sql, $args] = $this->fillQuery($cursor);
            $rows = $this->db->query($sql, [...$args, 100])->fetchAll();
            foreach ($rows as $row) {
                $record = self::shape($row);
                $values = [];
                foreach ($columns as $column) {
                    $v = $record[$column];
                    $values[] = is_string($v) && preg_match('/^[\s]*[=+@-]/', $v) ? "'" . $v : $v;
                }
                fputcsv($out, $values, ',', '"', '');
            }
            $cursor = count($rows) === 100 ? $rows[99]['id'] : null;
        } while ($cursor !== null && !connection_aborted());
        exit;
    }

    private function events(int $after): array
    {
        $window = $this->db->one('SELECT MIN(id) AS first_id,MAX(id) AS latest_id FROM browser_events');
        $latest = (int)$window['latest_id'];
        if ($after > 0 && ($after > $latest || ($window['first_id'] && $after < $window['first_id'] - 1))) {
            return [['id' => $latest, 'event_type' => 'reset_required', 'payload' => ['origin' => 'simulation']]];
        }
        return array_map(self::shape(...), $this->db->query('SELECT id,event_type,job_id,payload_json,created_at
            FROM browser_events WHERE id>? ORDER BY id LIMIT 150', [$after ?: max(0, $latest - 150)])->fetchAll());
    }

    private function sse(int $after): never
    {
        header('Content-Type: text/event-stream');
        header('Cache-Control: no-cache, no-transform');
        header('X-Accel-Buffering: no');
        while (ob_get_level() > 0) {
            ob_end_flush();
        }
        // Release local PHP workers frequently when several dashboard tabs are open.
        echo "retry: 150\n: connected\n\n";
        flush();
        $end = microtime(true) + 2;
        $heartbeat = microtime(true) + 1;
        do {
            foreach ($this->events($after) as $event) {
                $after = (int)$event['id'];
                echo "id: $after\nevent: {$event['event_type']}\ndata: " . self::json($event) . "\n\n";
            }
            if (microtime(true) >= $heartbeat) {
                echo ": heartbeat\n\n";
                $heartbeat = microtime(true) + 1;
            }
            flush();
            usleep(200000);
        } while (!connection_aborted() && microtime(true) < $end);
        exit;
    }

    private function experiment(string $id): array
    {
        $row = $this->db->one('SELECT id,status,manifest_json,config_hash,source_revision,created_at,
            completed_at FROM experiments WHERE id=?', [$id]);
        $data = self::shape($row);
        $data['origin'] = 'simulation';
        return $data;
    }

    private function experimentExport(string $id): never
    {
        $format = $_GET['format'] ?? 'csv';
        $file = match ($format) {
            'csv' => 'attempts.csv', 'summary' => 'summaries.csv',
            'json' => 'summaries.json', 'manifest' => 'manifest.json',
            default => throw new ApiError(422, 'invalid_export', 'Unsupported export format'),
        };
        $row = $this->db->one('SELECT artifact_path FROM experiments WHERE id=?', [$id]);
        if (!$row) {
            throw new ApiError(404, 'not_found', 'Experiment not found');
        }
        $root = realpath(dirname(__DIR__, 2) . '/artifacts');
        $path = realpath($row['artifact_path'] . '/' . $file);
        if (!$root || !$path || !str_starts_with($path, $root . DIRECTORY_SEPARATOR)) {
            throw new ApiError(404, 'export_missing', 'Export is unavailable');
        }
        header('Content-Type: ' . (str_ends_with($file, '.json') ? 'application/json' : 'text/csv; charset=utf-8'));
        header("Content-Disposition: attachment; filename=\"simulated-$file\"");
        readfile($path);
        exit;
    }

    public function route(string $method, string $path): array
    {
        if ($path === '/api/comparisons' || str_starts_with($path, '/api/comparisons/')) {
            return (new ComparisonApi($this->db))->route($method, $path, $method === 'POST' ? $this->request() : null);
        }
        if ($method === 'GET') {
            $id = '([0-9a-f-]{36})';
            if ($path === '/api/health') {
                $this->db->query('SELECT 1');
                return ['database' => 'ok', 'origin' => 'simulation'];
            }
            if ($path === '/api/bootstrap') {
                return ['token' => Settings::get('FILLING_API_TOKEN'), 'origin' => 'simulation'];
            }
            if ($path === '/api/station') {
                return $this->station();
            }
            if ($path === '/api/scenarios') {
                return self::SCENARIOS;
            }
            if (preg_match('~^/api/models/(ml-[a-f0-9]{24})/predictions$~D', $path, $m)) {
                return array_map(self::shape(...), $this->db->query(
                    "SELECT f.id,f.origin,f.settled_sensor_g,f.model_fallback,f.finished_at,
                     JSON_EXTRACT(f.detail_json,'$.prediction_g') AS prediction_json,
                     JSON_EXTRACT(f.detail_json,'$.stop_measured_g') AS stop_json
                     FROM fills f JOIN jobs j ON j.id=f.job_id
                     WHERE f.model_id=? AND f.status='completed' AND j.source='live'
                     ORDER BY f.finished_at DESC LIMIT 50", [$m[1]])->fetchAll());
            }
            if ($path === '/api/station/trace') {
                // Repeated pause heartbeats must not displace earlier points on reload.
                return array_reverse($this->db->query(
                    "SELECT 'simulation' AS origin,t.sim_time_s,JSON_EXTRACT(t.payload_json,'$.measured_net_g') AS mass,t.fill_id
                     FROM telemetry t JOIN (
                       SELECT MAX(x.id) AS sample_id FROM telemetry x
                       WHERE x.fill_id=(SELECT y.fill_id FROM telemetry y JOIN stations s
                           ON s.active_job_id=y.job_id WHERE s.id=? ORDER BY y.id DESC LIMIT 1)
                       GROUP BY x.sim_time_s ORDER BY x.sim_time_s DESC LIMIT 601
                     ) latest ON latest.sample_id=t.id ORDER BY t.sim_time_s DESC", [self::STATION])->fetchAll());
            }
            if ($path === '/api/ai-lab') {
                // Offline AI lab report (python -m filling ai-lab). The browser edition serves the same file.
                $file = dirname(__DIR__, 2) . '/artifacts/ai/report.json';
                if (!is_file($file)) {
                    throw new ApiError(404, 'not_found', 'Run the AI lab to create its report');
                }
                return json_decode((string)file_get_contents($file), true, 64, JSON_THROW_ON_ERROR);
            }
            if ($path === '/api/models') {
                return array_map(self::shape(...), $this->db->query(
                    'SELECT id,sha256,feature_schema_json,metadata_json,created_at,
                    (SELECT COUNT(*) FROM fills WHERE model_id=models.id AND model_fallback IS NOT NULL) AS fallback_count
                    FROM models ORDER BY created_at DESC LIMIT 30')->fetchAll());
            }
            if (preg_match("~^/api/jobs/$id$~D", $path, $m)) {
                return $this->job($m[1]);
            }
            if (preg_match("~^/api/commands/$id$~D", $path, $m)) {
                return self::shape($this->db->one('SELECT id,job_id,action,status,expires_at,sent_at,
                    acked_at,retry_count,error_code,detail_json FROM commands WHERE id=?', [$m[1]]));
            }
            if ($path === '/api/fills') {
                return $this->fills();
            }
            if ($path === '/api/fills/export') {
                $this->streamCsv();
            }
            if (preg_match("~^/api/fills/$id(?:/(trace|evaluator))?$~D", $path, $m)) {
                if (($m[2] ?? '') === 'evaluator') {
                    $result = self::shape($this->db->one('SELECT id,true_net_g,origin FROM fills WHERE id=?', [$m[1]]));
                    return ['measurement' => 'Simulator ground truth', ...$result];
                }
                if (($m[2] ?? '') === 'trace') {
                    return self::shape($this->db->one('SELECT id,origin,detail_json,trace_json FROM fills WHERE id=?', [$m[1]]));
                }
                return self::shape($this->db->one('SELECT ' . self::FILL_COLUMNS .
                    ',f.detail_json FROM fills f JOIN jobs j ON j.id=f.job_id WHERE f.id=?', [$m[1]]));
            }
            if ($path === '/api/events/poll') {
                return $this->events(self::integer($_GET['after_id'] ?? '0', 0, PHP_INT_MAX));
            }
            if ($path === '/api/events') {
                $this->sse(self::integer($_SERVER['HTTP_LAST_EVENT_ID'] ?? $_GET['after_id'] ?? '0', 0, PHP_INT_MAX));
            }
            if ($path === '/api/experiments') {
                return array_map(self::shape(...), $this->db->query('SELECT id,status,config_hash,
                    source_revision,created_at,completed_at FROM experiments ORDER BY created_at DESC LIMIT 30')->fetchAll());
            }
            if (preg_match("~^/api/experiments/$id(?:/(export))?$~D", $path, $m)) {
                if (isset($m[2])) {
                    $this->experimentExport($m[1]);
                }
                return $this->experiment($m[1]);
            }
        }
        if ($method === 'POST' && $path === '/api/jobs') {
            http_response_code(202);
            return $this->createJob($this->request());
        }
        if ($method === 'POST' && preg_match('~^/api/jobs/([0-9a-f-]{36})/commands$~D', $path, $m)) {
            http_response_code(202);
            return $this->createCommand($m[1], $this->request());
        }
        throw new ApiError(404, 'not_found', 'Endpoint not found');
    }
}
