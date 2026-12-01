-- 在 02-schema.sql 后执行一次。
CREATE TABLE api_session (
    token_hash BINARY(32) PRIMARY KEY,
    account_id BIGINT UNSIGNED NOT NULL,
    expires_at DATETIME(3) NOT NULL,
    KEY ix_session_expiry (expires_at),
    FOREIGN KEY (account_id) REFERENCES user_account (account_id) ON DELETE CASCADE
) ENGINE=InnoDB;

INSERT INTO role VALUES ('STUDENT','学生'),('TEACHER','教师'),('ADMIN','管理员')
ON DUPLICATE KEY UPDATE role_name=role.role_name;
INSERT INTO permission VALUES ('selection.self','本人选退课'),('roster.own','查看本人授课名单'),
                              ('selection.manage','管理选课轮次')
ON DUPLICATE KEY UPDATE permission_name=permission.permission_name;
INSERT INTO role_permission VALUES ('STUDENT','selection.self'),('TEACHER','roster.own'),
                                   ('ADMIN','selection.manage')
ON DUPLICATE KEY UPDATE permission_code=role_permission.permission_code;
