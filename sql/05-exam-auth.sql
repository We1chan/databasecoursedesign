-- 考试服务登录与操作留痕，沿用 v2 公共账户、角色及师生身份。
-- 与 00-account-schema.sql 合库部署时共享 api_session，同时保留考试模块原有凭据与操作日志表。
SET NAMES utf8mb4;

CREATE TABLE exam_account_credential (
    account_id BIGINT UNSIGNED PRIMARY KEY,
    password_hash VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    CONSTRAINT fk_exam_credential_account FOREIGN KEY (account_id)
        REFERENCES user_account (account_id) ON DELETE CASCADE
) ENGINE=InnoDB COMMENT='由 CLI 为考试服务账号设置的密码摘要';

CREATE TABLE IF NOT EXISTS api_session (
    token_hash BINARY(32) PRIMARY KEY,
    account_id BIGINT UNSIGNED NOT NULL,
    expires_at DATETIME(3) NOT NULL,
    KEY ix_session_account_expiry (account_id, expires_at),
    KEY ix_session_expiry (expires_at),
    CONSTRAINT fk_api_session_account FOREIGN KEY (account_id)
        REFERENCES user_account (account_id) ON DELETE CASCADE
) ENGINE=InnoDB COMMENT='教务 API 有效会话，只保存令牌摘要';

CREATE TABLE operation_log (
    log_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    actor_id BIGINT UNSIGNED NOT NULL,
    action_code VARCHAR(48) NOT NULL,
    target_kind VARCHAR(32) NOT NULL,
    target_ref VARCHAR(96) NOT NULL,
    result_code VARCHAR(24) NOT NULL,
    acted_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    KEY ix_operation_actor_time (actor_id, acted_at),
    KEY ix_operation_action_time (action_code, acted_at),
    CONSTRAINT fk_operation_actor FOREIGN KEY (actor_id) REFERENCES user_account (account_id)
) ENGINE=InnoDB COMMENT='考试服务操作审计';
