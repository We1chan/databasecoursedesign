-- ============================================================================
-- 教务系统 v2 正式主干｜07 评教管理模块表结构 DDL（2 张核心表）
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 设计依据（落实 2026-12-08 课堂审阅意见）：
--   1. 删除原 eval_target（评教对象）与 eval_assignment（待评快照）：待评列表由
--      enrollment × section_teacher − evaluation 实时查询得出（见 v_student_pending_eval）。
--   2. 合并原 evaluation + eval_answer + eval_scheme + eval_indicator + eval_result +
--      eval_indicator_result 为单张 evaluation 表：直接记录 4 项指标得分、自动生成的
--      总评分数与文字建议；教师汇总与匿名隔离通过视图 v_teacher_eval_summary 实现。
--   3. 保留 eval_batch 管控每学期评教开放时间窗（每学期仅开放一次、过期关闭不可重开），
--      支撑“时间窗外拒绝提交”边界约束测试。
--   4. 严格限定“只有选了该教学班的学生，才能给该教学班的任课老师评教”：
--      evaluation 同时通过外键锚定 enrollment 与 section_teacher(section_id, teacher_no)，
--      并由触发器强制校验 enrollment.section_id = evaluation.section_id 与有效在选状态。
-- ============================================================================

SET NAMES utf8mb4;

-- 1. 评教批次表（管控开放时间窗；关闭后不可重开，过期不补评）
CREATE TABLE eval_batch (
    batch_id   BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    term_code  CHAR(11)        NOT NULL COMMENT '所属学年学期',
    batch_name VARCHAR(80)     NOT NULL COMMENT '批次名称，如 2026秋期末教学评价',
    opens_at   DATETIME(3)     NOT NULL COMMENT '开放开始时间（UTC）',
    closes_at  DATETIME(3)     NOT NULL COMMENT '开放截止时间（UTC，半开区间）',
    status     ENUM('DRAFT','OPEN','CLOSED') NOT NULL DEFAULT 'DRAFT'
               COMMENT 'DRAFT草稿 / OPEN开放评教中 / CLOSED已截止（不可重开）',

    UNIQUE KEY uq_eval_batch_term_name (term_code, batch_name),
    KEY        ix_eval_batch_term_stat (term_code, status, opens_at, closes_at),

    CONSTRAINT fk_eb_term   FOREIGN KEY (term_code) REFERENCES term (term_code),
    CONSTRAINT ck_eb_window CHECK (closes_at > opens_at)
) ENGINE=InnoDB COMMENT='评教模块：评教开放批次与时间窗';

-- 2. 学生评教表（合并评价、各指标分与总分；锚定 enrollment 与 section_teacher）
CREATE TABLE evaluation (
    eval_id        BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    batch_id       BIGINT UNSIGNED NOT NULL COMMENT '所属评教批次',
    enrollment_id  BIGINT UNSIGNED NOT NULL COMMENT '学生选课记录（没选课不可评）',
    section_id     BIGINT UNSIGNED NOT NULL COMMENT '所属教学班（触发器锁死与 enrollment.section_id 一致）',
    teacher_no     VARCHAR(20)     NOT NULL COMMENT '被评任课教师工号（复合外键锁死必属本班授课团队）',
    attitude_score DECIMAL(5,2)    NOT NULL COMMENT '指标1：教学态度（0..100，权重25%）',
    content_score  DECIMAL(5,2)    NOT NULL COMMENT '指标2：教学内容（0..100，权重25%）',
    method_score   DECIMAL(5,2)    NOT NULL COMMENT '指标3：教学方法（0..100，权重25%）',
    effect_score   DECIMAL(5,2)    NOT NULL COMMENT '指标4：教学效果（0..100，权重25%）',
    total_score    DECIMAL(5,2) GENERATED ALWAYS AS (
        ROUND((attitude_score + content_score + method_score + effect_score) / 4, 2)
    ) STORED COMMENT '综合评教总分（自动加权计算，零冗余不一致）',
    comment_text   VARCHAR(1000)   NULL COMMENT '匿名文字建议',
    submitted_at   DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),

    -- 同一学生在同批次中对同一教学班的同一位任课教师至多评价一次
    UNIQUE KEY uq_eval_once           (batch_id, enrollment_id, teacher_no),
    -- 支撑“先评教后查成绩”及待评清单实时反连接索引查找
    KEY        ix_eval_enroll_batch   (enrollment_id, batch_id, teacher_no),
    -- 支撑教师汇总与教务评教后 10% 统计的覆盖索引扫描
    KEY        ix_eval_batch_teacher  (batch_id, teacher_no, section_id, total_score, attitude_score, content_score, method_score, effect_score),

    CONSTRAINT fk_eval_batch           FOREIGN KEY (batch_id)               REFERENCES eval_batch (batch_id),
    CONSTRAINT fk_eval_enrollment      FOREIGN KEY (enrollment_id)          REFERENCES enrollment (enrollment_id),
    CONSTRAINT fk_eval_section_teacher FOREIGN KEY (section_id, teacher_no) REFERENCES section_teacher (section_id, teacher_no),

    CONSTRAINT ck_eval_scores CHECK (
        attitude_score BETWEEN 0.00 AND 100.00
        AND content_score BETWEEN 0.00 AND 100.00
        AND method_score  BETWEEN 0.00 AND 100.00
        AND effect_score  BETWEEN 0.00 AND 100.00
    )
) ENGINE=InnoDB COMMENT='评教模块：学生评教记录（合并得分与分项，锚定选课与授课教师）';
