-- 公共登录、会话与账号模块的操作审计。已有 v2 库在 00-base-schema.sql 之后增量执行一次。
-- 未设置密码的已有账户仍可用于数据库业务归因，设置密码后才允许 API 登录。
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

CREATE TABLE account_operation_log (
    log_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    actor_id BIGINT UNSIGNED NOT NULL,
    target_account_id BIGINT UNSIGNED NOT NULL,
    action_code VARCHAR(48) NOT NULL,
    acted_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    KEY ix_account_log_actor_time (actor_id, acted_at),
    KEY ix_account_log_target_time (target_account_id, acted_at),
    CONSTRAINT fk_account_log_actor FOREIGN KEY (actor_id) REFERENCES user_account (account_id),
    CONSTRAINT fk_account_log_target FOREIGN KEY (target_account_id) REFERENCES user_account (account_id)
) ENGINE=InnoDB COMMENT='账号模块：成功的开户、锁定、解锁及改密记录';
