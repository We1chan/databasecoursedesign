-- 公共登录凭据、共享会话与全系统统一操作审计日志。
-- 已有 v2 库在 00-base-schema.sql 之后增量执行一次。
-- 未设置密码的已有账户仍可用于数据库业务归因，设置密码后才允许 API 登录。
SET NAMES utf8mb4;

ALTER TABLE user_account
    ADD COLUMN password_hash VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NULL,
    ADD COLUMN last_login_at DATETIME(3) NULL,
    ADD CONSTRAINT ck_user_login_identity CHECK (
        password_hash IS NULL
        OR (role_code = 'STUDENT' AND student_no IS NOT NULL AND teacher_no IS NULL)
        OR (role_code = 'TEACHER' AND teacher_no IS NOT NULL AND student_no IS NULL)
        OR (role_code = 'ADMIN' AND student_no IS NULL AND teacher_no IS NULL)
    );

CREATE TABLE api_session (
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
    result_code VARCHAR(24) NOT NULL DEFAULT 'OK',
    acted_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    KEY ix_operation_actor_time (actor_id, acted_at),
    KEY ix_operation_action_time (action_code, acted_at),
    KEY ix_operation_target_time (target_kind, target_ref, acted_at),
    CONSTRAINT fk_operation_actor FOREIGN KEY (actor_id) REFERENCES user_account (account_id)
) ENGINE=InnoDB COMMENT='全系统统一操作审计日志（账号/考试/教务关键写操作共用）';
