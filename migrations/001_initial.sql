CREATE TABLE IF NOT EXISTS stations (
 id VARCHAR(32) PRIMARY KEY, state VARCHAR(24) NOT NULL DEFAULT 'OFFLINE',
 online BOOLEAN NOT NULL DEFAULT 0, active_job_id CHAR(36), boot_id CHAR(36),
 last_seen_at DATETIME(6), status_at DATETIME(6), revision BIGINT NOT NULL DEFAULT 0,
 payload_json JSON
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS models (
 id VARCHAR(64) PRIMARY KEY, artifact_path VARCHAR(512) NOT NULL, sha256 CHAR(64) NOT NULL,
 feature_schema_json JSON NOT NULL, metadata_json JSON NOT NULL, created_at DATETIME(6) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS jobs (
 id CHAR(36) PRIMARY KEY, station_id VARCHAR(32) NOT NULL, status VARCHAR(24) NOT NULL,
 mode VARCHAR(12) NOT NULL, target_g DOUBLE NOT NULL, tolerance_g DOUBLE NOT NULL,
 batch_size SMALLINT UNSIGNED NOT NULL, scenario_json JSON NOT NULL, seed BIGINT UNSIGNED NOT NULL,
 config_hash CHAR(64) NOT NULL, model_id VARCHAR(64), created_at DATETIME(6) NOT NULL,
 started_at DATETIME(6), finished_at DATETIME(6), source VARCHAR(16) NOT NULL DEFAULT 'live',
 FOREIGN KEY(station_id) REFERENCES stations(id), FOREIGN KEY(model_id) REFERENCES models(id),
 INDEX(station_id, source, status), INDEX(mode, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS commands (
 id CHAR(36) PRIMARY KEY, job_id CHAR(36) NOT NULL, action VARCHAR(32) NOT NULL,
 payload_json JSON NOT NULL, status VARCHAR(16) NOT NULL, expires_at DATETIME(6) NOT NULL,
 created_at DATETIME(6) NOT NULL, sent_at DATETIME(6), acked_at DATETIME(6),
 retry_count INT NOT NULL DEFAULT 0, error_code VARCHAR(255), detail_json JSON,
 FOREIGN KEY(job_id) REFERENCES jobs(id), INDEX(status, created_at), INDEX(job_id, action, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS fills (
 id CHAR(36) PRIMARY KEY, job_id CHAR(36) NOT NULL, ordinal SMALLINT UNSIGNED NOT NULL,
 status VARCHAR(24) NOT NULL, target_g DOUBLE NOT NULL, cutoff_g DOUBLE,
 settled_sensor_g DOUBLE, reference_net_g DOUBLE, true_net_g DOUBLE, error_g DOUBLE,
 within_tolerance BOOLEAN, fill_duration_s DOUBLE, cycle_duration_s DOUBLE NOT NULL,
 fault_code VARCHAR(64), model_id VARCHAR(64), model_fallback VARCHAR(64),
 origin VARCHAR(16) NOT NULL, started_at DATETIME(6) NOT NULL, finished_at DATETIME(6) NOT NULL,
 detail_json JSON NOT NULL, trace_json JSON,
 FOREIGN KEY(job_id) REFERENCES jobs(id), FOREIGN KEY(model_id) REFERENCES models(id),
 UNIQUE(job_id, ordinal), INDEX(finished_at DESC, id DESC), INDEX(status, finished_at DESC)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS telemetry (
 id BIGINT AUTO_INCREMENT PRIMARY KEY, station_id VARCHAR(32) NOT NULL, job_id CHAR(36), fill_id CHAR(36),
 boot_id CHAR(36) NOT NULL, sequence BIGINT NOT NULL, sim_time_s DOUBLE NOT NULL,
 received_at DATETIME(6) NOT NULL, payload_json JSON NOT NULL,
 FOREIGN KEY(station_id) REFERENCES stations(id), FOREIGN KEY(job_id) REFERENCES jobs(id),
 UNIQUE(station_id, boot_id, sequence), INDEX(received_at), INDEX(fill_id, sequence)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS processed_events (
 event_id CHAR(36) PRIMARY KEY, received_at DATETIME(6) NOT NULL, INDEX(received_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS browser_events (
 id BIGINT AUTO_INCREMENT PRIMARY KEY, event_type VARCHAR(24) NOT NULL, job_id CHAR(36),
 payload_json JSON NOT NULL, created_at DATETIME(6) NOT NULL,
 FOREIGN KEY(job_id) REFERENCES jobs(id), INDEX(created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS experiments (
 id CHAR(36) PRIMARY KEY, status VARCHAR(24) NOT NULL, manifest_json JSON NOT NULL,
 config_hash CHAR(64) NOT NULL, source_revision VARCHAR(80) NOT NULL, created_at DATETIME(6) NOT NULL,
 completed_at DATETIME(6), artifact_path VARCHAR(512) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS experiment_jobs (
 experiment_id CHAR(36) NOT NULL, job_id CHAR(36) NOT NULL, scenario VARCHAR(32) NOT NULL,
 block SMALLINT NOT NULL, execution_order SMALLINT NOT NULL, PRIMARY KEY(experiment_id, job_id),
 FOREIGN KEY(experiment_id) REFERENCES experiments(id), FOREIGN KEY(job_id) REFERENCES jobs(id),
 INDEX(experiment_id, scenario, block)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
INSERT INTO stations (id) VALUES ('station-01') ON DUPLICATE KEY UPDATE id=id;
