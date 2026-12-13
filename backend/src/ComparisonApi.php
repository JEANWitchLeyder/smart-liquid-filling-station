<?php
declare(strict_types=1);

final class ComparisonApi
{
    private const SCENARIOS = ['nominal', 'flow_shift', 'delayed_noisy', 'pump_delay', 'sensor_noise'];
    private const MODES = ['timer', 'fixed', 'adaptive'];
    private const SPEEDS = [0.5, 1.0, 2.0];
    private const NOTICE = 'SIMULATION — synthetic data';

    public function __construct(private Database $db)
    {
    }

    private function worker(bool $lock = false): array
    {
        $row = $this->db->one("SELECT active_id,seen_at,(seen_at >= TIMESTAMPADD(SECOND,-3,UTC_TIMESTAMP(6))) AS fresh
             FROM comparison_worker WHERE id=1" . ($lock ? ' FOR UPDATE' : ''));
        $worker = Api::shape($row);
        $worker['online'] = (bool)$worker['fresh'];
        unset($worker['fresh']);
        return $worker;
    }

    private function validate(array $input): array
    {
        $fields = [];
        $target = $input['target_g'] ?? null;
        $tolerance = $input['tolerance_g'] ?? null;
        $mode = $input['mode'] ?? null;
        $scenario = $input['scenario'] ?? null;
        $batch = $input['batch_size'] ?? null;
        $seed = $input['seed'] ?? null;
        $speed = $input['speed'] ?? null;
        if (!Api::number($target, 20, 200)) {
            $fields['target_g'] = 'Enter 20 through 200 g.';
        }
        if (!Api::number($tolerance, .1, 10)) {
            $fields['tolerance_g'] = 'Enter 0.1 through 10 g.';
        }
        if (!in_array($mode, self::MODES, true)) {
            $fields['mode'] = 'Choose a conventional controller.';
        }
        if (!in_array($scenario, self::SCENARIOS, true)) {
            $fields['scenario'] = 'Choose a valid scenario.';
        }
        if (!is_int($batch) || $batch < 1 || $batch > 50) {
            $fields['batch_size'] = 'Enter 1 through 50 trials.';
        }
        if (!is_int($seed) || $seed < 0 || $seed > 4294967295) {
            $fields['seed'] = 'Enter an integer from 0 through 4294967295.';
        }
        if (!Api::number($speed, .5, 2) || !in_array((float)$speed, self::SPEEDS, true)) {
            $fields['speed'] = 'Choose 0.5×, 1× or 2×.';
        }
        if ($fields) {
            throw new ApiError(422, 'validation', 'Check the comparison settings', $fields);
        }
        return ['target_g' => (float)$target, 'tolerance_g' => (float)$tolerance, 'mode' => $mode,
            'scenario' => $scenario, 'batch_size' => $batch, 'seed' => $seed, 'speed' => (float)$speed];
    }

    private function command(string $run, string $action, array $parameters = []): string
    {
        $id = Api::uuid();
        $this->db->query("INSERT INTO comparison_commands(id,run_id,action,parameters_json,status,created_at)
            VALUES(?,?,?,?,'pending',UTC_TIMESTAMP(6))", [$id, $run, $action, json_encode((object)$parameters, JSON_THROW_ON_ERROR)]);
        return $id;
    }

    private function reserve(): array
    {
        $this->db->pdo->beginTransaction();
        $worker = $this->worker(true);
        if (!$worker['online']) {
            throw new ApiError(503, 'comparison_offline', 'Comparison worker is unavailable');
        }
        return $worker;
    }

    private function start(array $input): array
    {
        $cfg = $this->validate($input);
        if ($this->reserve()['active_id'] !== null) {
            throw new ApiError(409, 'comparison_active', 'There is already an active comparison');
        }
        $model = $this->db->one('SELECT id,sha256 FROM models ORDER BY created_at DESC,id DESC LIMIT 1');
        $hashInput = $cfg;
        unset($hashInput['speed']);
        $hashInput['model_sha256'] = $model['sha256'] ?? null;
        $hashInput['physics_dt_s'] = .01;
        $hashInput['seed_namespace'] = 'paired-demonstration-v1';
        $id = Api::uuid();
        $this->db->query("INSERT INTO comparison_runs(id,status,config_json,config_hash,model_id,created_at,updated_at)
             VALUES(?,'queued',?,?,?,UTC_TIMESTAMP(6),UTC_TIMESTAMP(6))",
            [$id, json_encode($cfg, JSON_THROW_ON_ERROR), hash('sha256', json_encode($hashInput, JSON_THROW_ON_ERROR)), $model['id'] ?? null]);
        $this->db->query('UPDATE comparison_worker SET active_id=? WHERE id=1', [$id]);
        $command = $this->command($id, 'start');
        $this->db->pdo->commit();
        return ['id' => $id, 'command_id' => $command];
    }

    private function change(string $run, array $input): array
    {
        $action = $input['action'] ?? null;
        if (!in_array($action, ['pause', 'resume', 'reset', 'speed'], true)) {
            throw new ApiError(422, 'invalid_action', 'Choose a valid comparison action');
        }
        $parameters = [];
        if ($action === 'speed') {
            $speed = $input['speed'] ?? null;
            if (!Api::number($speed, .5, 2) || !in_array((float)$speed, self::SPEEDS, true)) {
                throw new ApiError(422, 'invalid_speed', 'Choose 0.5×, 1× or 2×');
            }
            $parameters['speed'] = (float)$speed;
        }
        if ($this->reserve()['active_id'] !== $run) {
            throw new ApiError(409, 'comparison_inactive', 'This comparison is no longer active');
        }
        if ($this->db->one("SELECT id FROM comparison_commands WHERE run_id=? AND status='pending' LIMIT 1", [$run])) {
            throw new ApiError(409, 'command_pending', 'Wait for the worker to acknowledge the current command');
        }
        $command = $this->command($run, $action, $parameters);
        $this->db->pdo->commit();
        return ['id' => $run, 'command_id' => $command];
    }

    private function records(string $run): array
    {
        return array_map(static function (array $row): array {
            $bottle = Api::shape($row)['payload'];
            // Ground truth is available only in the scene payload or explicitly requested details.
            unset($bottle['true_net_g']);
            return $bottle;
        }, $this->db->query('SELECT payload_json FROM comparison_bottles WHERE run_id=? ORDER BY trial,side', [$run])->fetchAll());
    }

    private function detail(string $run): array
    {
        $output = Api::shape($this->db->one('SELECT * FROM comparison_runs WHERE id=?', [$run]));
        $output['origin'] = 'simulation';
        $records = $this->records($run);
        $output['bottles'] = $records;
        $output['worker'] = $this->worker();
        $output['summary'] = [];
        foreach (['conventional','ml'] as $side) {
            $rows = array_filter($records, fn(array $r) => $r['station_id'] === $side);
            $completed = array_filter($rows, fn(array $r) => $r['status'] === 'completed');
            $count = count($completed);
            $output['summary'][$side] = [
                'completed' => $count,
                'faulted' => count(array_filter($rows, fn(array $r) => $r['status'] === 'fault')),
                'within' => count(array_filter($completed, fn(array $r) => $r['within_tolerance'] === true)),
                'mae_g' => $count ? array_sum(array_map(fn(array $r) => abs($r['error_g']), $completed)) / $count : null,
                'mean_cycle_s' => $count ? array_sum(array_column($completed, 'cycle_duration_s')) / $count : null,
            ];
        }
        return $output;
    }

    private function export(string $run): never
    {
        $data = $this->detail($run);
        $cols = ['origin','notice','comparison_id','config_hash','scenario','trial','trial_id','id','station_id',
            'controller','paired_seed','model_id','model_version','model_sha256','status','target_g','tolerance_g','cutoff_g','stop_measured_g',
            'prediction_g','model_fallback','runtime_fallbacks','settled_sensor_g','reference_net_g','error_g','within_tolerance',
            'cycle_duration_s','fault_code'];
        header('Content-Type: text/csv; charset=utf-8');
        header('Content-Disposition: attachment; filename="simulated-comparison.csv"');
        $stream = fopen('php://output', 'w');
        fputcsv($stream, $cols, ',', '"', '');
        foreach ($data['bottles'] as $row) {
            $row['config_hash'] = $data['config_hash'];
            $row['scenario'] = $data['config']['scenario'];
            $row['notice'] = self::NOTICE;
            $row['runtime_fallbacks'] = implode('|', $row['runtime_fallbacks'] ?? []);
            if ($row['station_id'] === 'ml') {
                $row['model_version'] = $data['snapshot']['model']['version'] ?? '';
                $row['model_sha256'] = $data['snapshot']['model']['sha256'] ?? '';
            }
            $values = array_map(static function ($name) use ($row) {
                $value = $row[$name] ?? '';
                if (is_bool($value)) {
                    return $value ? 'true' : 'false';
                }
                return is_string($value) && preg_match('/^\s*[=+@-]/', $value) ? "'" . $value : $value;
            }, $cols);
            fputcsv($stream, $values, ',', '"', '');
        }
        exit;
    }

    public function route(string $method, string $path, ?array $input): array
    {
        $id = '([0-9a-f-]{36})';
        if ($path === '/api/comparisons' && $method === 'POST') {
            http_response_code(202);
            return $this->start($input);
        }
        if ($path === '/api/comparisons' && $method === 'GET') {
            return ['origin' => 'simulation', 'worker' => $this->worker(),
                'items' => array_map(Api::shape(...), $this->db->query('SELECT id,status,config_json,model_id,created_at
                    FROM comparison_runs ORDER BY created_at DESC LIMIT 30')->fetchAll())];
        }
        if ($method === 'POST' && preg_match("~^/api/comparisons/$id/commands$~D", $path, $m)) {
            http_response_code(202);
            return $this->change($m[1], $input);
        }
        if ($method === 'GET' && preg_match("~^/api/comparisons/commands/$id$~D", $path, $m)) {
            return Api::shape($this->db->one('SELECT id,run_id,action,status,reason,acknowledged_at
                FROM comparison_commands WHERE id=?', [$m[1]]));
        }
        if ($method === 'GET' && preg_match("~^/api/comparisons/$id$~D", $path, $m)) {
            return $this->detail($m[1]);
        }
        if ($method === 'GET' && preg_match("~^/api/comparisons/$id/export$~D", $path, $m)) {
            $this->export($m[1]);
        }
        if ($method === 'GET' && preg_match("~^/api/comparisons/$id/bottles/$id$~D", $path, $m)) {
            $row = Api::shape($this->db->one('SELECT payload_json,trace_json FROM comparison_bottles WHERE run_id=? AND id=?', [$m[1], $m[2]]));
            $truth = $row['payload']['true_net_g'];
            unset($row['payload']['true_net_g']);
            $row['evaluator'] = ['measurement' => 'Simulator ground truth', 'true_net_g' => $truth];
            return $row;
        }
        throw new ApiError(404, 'not_found', 'Comparison endpoint not found');
    }
}
