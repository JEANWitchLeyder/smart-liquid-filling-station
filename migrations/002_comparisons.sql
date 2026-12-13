CREATE TABLE IF NOT EXISTS comparison_runs (
    id CHAR(36) PRIMARY KEY,
    status VARCHAR(16) NOT NULL,
    config_json JSON NOT NULL,
    config_hash CHAR(64) NOT NULL,
    model_id VARCHAR(80),
    snapshot_json JSON,
    created_at DATETIME(6) NOT NULL,
    updated_at DATETIME(6) NOT NULL,
    INDEX(created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS comparison_worker (
    id TINYINT PRIMARY KEY,
    active_id CHAR(36),
    seen_at DATETIME(6),
    FOREIGN KEY (active_id) REFERENCES comparison_runs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO comparison_worker(id) VALUES (1) ON DUPLICATE KEY UPDATE id=id;

CREATE TABLE IF NOT EXISTS comparison_commands (
    id CHAR(36) PRIMARY KEY,
    run_id CHAR(36) NOT NULL,
    action VARCHAR(12) NOT NULL,
    parameters_json JSON NOT NULL,
    status VARCHAR(12) NOT NULL,
    reason VARCHAR(160),
    created_at DATETIME(6) NOT NULL,
    acknowledged_at DATETIME(6),
    FOREIGN KEY (run_id) REFERENCES comparison_runs(id),
    INDEX(status,created_at,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS comparison_bottles (
    id CHAR(36) PRIMARY KEY,
    run_id CHAR(36) NOT NULL,
    trial SMALLINT UNSIGNED NOT NULL,
    side VARCHAR(12) NOT NULL,
    payload_json JSON NOT NULL,
    trace_json JSON NOT NULL,
    FOREIGN KEY (run_id) REFERENCES comparison_runs(id),
    UNIQUE (run_id,trial,side)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
