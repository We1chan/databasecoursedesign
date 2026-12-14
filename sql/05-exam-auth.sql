-- 考试服务认证与操作留痕复用 00-account-schema.sql 提供的 user_account.password_hash、
-- api_session 与统一 operation_log；此处保留幂等兜底定义以便独立加载。
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS api_session (
    token_hash BINARY(32) PRIMARY KEY,
    account_id BIGINT UNSIGNED NOT NULL,
    expires_at DATETIME(3) NOT NULL,
    KEY ix_session_account_expiry (account_id, expires_at),
    KEY ix_session_expiry (expires_at),
    CONSTRAINT fk_api_session_account FOREIGN KEY (account_id)
        REFERENCES user_account (account_id) ON DELETE CASCADE
) ENGINE=InnoDB COMMENT='教务 API 有效会话，只保存令牌摘要';

CREATE TABLE IF NOT EXISTS operation_log (
    log_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    actor_id BIGINT UNSIGNED NOT NULL,
    action_code VARCHAR(48) NOT NULL,
    target_kind VARCHAR(32) NOT NULL,
    target_ref VARCHAR(96) NOT NULL,
    result_code VARCHAR(24) NOT NULL DEFAULT 'OK',
    acted_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    KEY ix_operation_actor_time (actor_id, acted_at),
    KEY ix_operation_action_time (action_code, acted_at),
    KEY ix_operation_target_time (target_kind, target_ref, acted_at),
    CONSTRAINT fk_operation_actor FOREIGN KEY (actor_id) REFERENCES user_account (account_id)
) ENGINE=InnoDB COMMENT='全系统统一操作审计日志（账号/考试/教务关键写操作共用）';
