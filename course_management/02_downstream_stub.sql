-- ============================================================================
-- 课程管理模块（除选课外）｜下游最小选课桩表
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 说明：
--   本文件仅包含下游选课模块的最小 enrollment 表结构，用于本模块独立验证：
--     1. 第 5 道安检关（开学/选课后调课时校验已选且未免听学生不撞车）；
--     2. 学生周课表视图 v_student_timetable。
--   全组联调合库时，直接替换为选课模块（modules/selection/）的正式 enrollment 表。
-- ============================================================================

SET NAMES utf8mb4;

CREATE TABLE enrollment (
    enrollment_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    section_id    BIGINT UNSIGNED NOT NULL,
    student_no    CHAR(10)        NOT NULL,
    state         ENUM('ENROLLED','DROPPED','COMPLETED') NOT NULL DEFAULT 'ENROLLED',
    is_exempt     BOOLEAN         NOT NULL DEFAULT FALSE COMMENT '是否免听（免听不参与上课时间冲突检测）',

    UNIQUE KEY uq_enroll_student_section (student_no, section_id),
    KEY        ix_enroll_section_state   (section_id, state, is_exempt, student_no),
    CONSTRAINT fk_enroll_section FOREIGN KEY (section_id) REFERENCES teaching_section (section_id),
    CONSTRAINT fk_enroll_student FOREIGN KEY (student_no) REFERENCES student (student_no),
    CONSTRAINT ck_enroll_exempt  CHECK (is_exempt IN (0, 1))
) ENGINE=InnoDB COMMENT='下游桩表：最小选课记录（总装时替换为选课模块正式表）';
