-- ============================================================================
-- 教务系统 v2 正式主干｜02 选课模块最小接口占位表
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 说明：
--   本文件提供最小 enrollment 表结构，使 03-course-routines.sql（第5道安检关：
--   开学后调课防已选学生撞车）与 04-course-views.sql（v_student_timetable）
--   在选课模块尚未合入前即可直接部署运行。
--   选课模块 PR 合入时，请直接将本文件替换为正式的 02-selection-schema.sql
--   （保持 enrollment 主键、section_id/student_no 外键及 state/is_exempt 列兼容）。
--   注意：v2 教学班表为 teaching_section（v1 的 section 已移除），选课外键须引用
--   teaching_section(section_id)；公共基础表直接复用 00-base-schema.sql，勿重复建表。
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
) ENGINE=InnoDB COMMENT='选课模块最小接口占位表（待选课 PR 替换为正式表）';
