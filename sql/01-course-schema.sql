-- ============================================================================
-- 课程管理模块（除选课外）｜核心表结构 DDL（4 层 10 张核心表）
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 架构分层：
--   第 1 层 · 时间刻度        ：term, period_time
--   第 2 层 · 培养方案与课程库 ：course, program, program_course
--   第 3 层 · 开课教学班枢纽   ：teaching_section, section_teacher, section_class
--   第 4 层 · 排课与调停课     ：course_schedule, schedule_adjustment
--
-- 核心设计原则：
--   1. 课程库采用“一码一规格”，同名不同学分分配不同课程编号；与培养方案为 M:N 关系。
--   2. 教学班授课团队独立为 section_teacher（含角色与录分权限开关），排课段通过复合外键
--      (section_id, teacher_no) 强制校验授课老师必属本班团队。
--   3. 教学班采用木桶联动容量：effective_capacity 由所有有效排课教室的最小座位数与
--      planned_capacity 共同封顶。
--   4. 排课安排采用“规律融合 + 30位开关位图 week_mask”，禁止双师同堂，按排课段标注
--      理论/实验类型与教室类型要求。
--   5. 受控反范式：course_schedule 冗余 term_code 并通过复合外键 (section_id, term_code)
--      从物理层锁死跨表一致性，配合复合索引支撑单表高效率冲突扫描。
-- ============================================================================

SET NAMES utf8mb4;

-- ----------------------------------------------------------------------------
-- 第 1 层：时间刻度（2 张表）
-- ----------------------------------------------------------------------------

-- 1. 学年学期表
CREATE TABLE term (
    term_code     CHAR(11)         PRIMARY KEY COMMENT '学期代码，如 2026-2027-1',
    term_name     VARCHAR(60)      NOT NULL    COMMENT '可读名称，如 2026-2027学年秋季学期',
    start_date    DATE             NOT NULL    COMMENT '第 1 教学周周一日期',
    week_count    TINYINT UNSIGNED NOT NULL    COMMENT '本学期总教学周数（1..30）',
    is_current    BOOLEAN          NOT NULL DEFAULT FALSE COMMENT '是否当前学期',
    -- 生成列 + 唯一索引：物理层保证全表至多只有 1 个当前学期
    current_guard TINYINT GENERATED ALWAYS AS (IF(is_current, 1, NULL)) VIRTUAL,

    UNIQUE KEY uq_term_current (current_guard),
    CONSTRAINT ck_term_weeks   CHECK (week_count BETWEEN 1 AND 30),
    CONSTRAINT ck_term_current CHECK (is_current IN (0, 1))
) ENGINE=InnoDB COMMENT='第1层：学年学期';

-- 2. 节次时间表（全校统一作息刻度，1..14 节）
CREATE TABLE period_time (
    period_no  TINYINT UNSIGNED NOT NULL PRIMARY KEY COMMENT '节次编号（1..14）',
    start_time TIME             NOT NULL             COMMENT '上课时刻',
    end_time   TIME             NOT NULL             COMMENT '下课时刻',
    day_part   ENUM('MORNING','AFTERNOON','EVENING') NOT NULL COMMENT '所属时段',

    CONSTRAINT ck_period_no    CHECK (period_no BETWEEN 1 AND 14),
    CONSTRAINT ck_period_order CHECK (end_time > start_time)
) ENGINE=InnoDB COMMENT='第1层：节次作息时间';

-- ----------------------------------------------------------------------------
-- 第 2 层：培养方案与课程库（3 张表）
-- ----------------------------------------------------------------------------

-- 3. 全校课程库（方案 A：一码一规格，学分与理论/实验学时随课程编号固定）
CREATE TABLE course (
    course_code     VARCHAR(20)       PRIMARY KEY COMMENT '课程编号（一码一规格）',
    course_name     VARCHAR(120)      NOT NULL    COMMENT '课程名称',
    department_code VARCHAR(10)       NOT NULL    COMMENT '开课学院',
    credits         DECIMAL(4,2)      NOT NULL    COMMENT '学分（支持如 0.4、2.5 等小数）',
    lecture_hours   SMALLINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '理论讲课学时',
    lab_hours       SMALLINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '实验/上机/实践学时',
    total_hours     SMALLINT UNSIGNED GENERATED ALWAYS AS (lecture_hours + lab_hours) STORED
                                                  COMMENT '总学时（自动汇总，零冗余冲突）',
    assessment_type ENUM('EXAM','ASSESSMENT') NOT NULL COMMENT '考核方式：考试/考查',
    course_category VARCHAR(40)       NOT NULL    COMMENT '课程大类（学科基础/专业核心/实践等）',
    is_active       BOOLEAN           NOT NULL DEFAULT TRUE COMMENT '是否在用（淘汰课程停用不删）',

    KEY ix_course_dept_active (department_code, is_active),
    CONSTRAINT fk_course_dept    FOREIGN KEY (department_code) REFERENCES department (department_code),
    CONSTRAINT ck_course_credits CHECK (credits >= 0),
    CONSTRAINT ck_course_hours   CHECK (lecture_hours + lab_hours > 0),
    CONSTRAINT ck_course_active  CHECK (is_active IN (0, 1))
) ENGINE=InnoDB COMMENT='第2层：全校课程库';

-- 4. 培养方案主表（每个专业每个入学年级对应一套四年培养方案）
CREATE TABLE program (
    program_id             BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    major_code             VARCHAR(16)       NOT NULL COMMENT '适用专业',
    entry_year             SMALLINT UNSIGNED NOT NULL COMMENT '适用入学年级，如 2024',
    program_name           VARCHAR(120)      NOT NULL COMMENT '方案名称',
    required_total_credits DECIMAL(5,1)      NOT NULL COMMENT '毕业最低总学分要求',
    status                 ENUM('DRAFT','ACTIVE','ARCHIVED') NOT NULL DEFAULT 'ACTIVE',

    UNIQUE KEY uq_program_major_year (major_code, entry_year),
    CONSTRAINT fk_program_major   FOREIGN KEY (major_code) REFERENCES major (major_code),
    CONSTRAINT ck_program_year    CHECK (entry_year BETWEEN 1950 AND 2100),
    CONSTRAINT ck_program_credits CHECK (required_total_credits > 0)
) ENGINE=InnoDB COMMENT='第2层：培养方案主表';

-- 5. 培养方案-课程关联表（M:N 桥梁，承载特定方案下的属性、建议学期与课组）
CREATE TABLE program_course (
    program_id     BIGINT UNSIGNED  NOT NULL,
    course_code    VARCHAR(20)      NOT NULL,
    course_attr    ENUM('REQUIRED','ELECTIVE','FREE_ELECTIVE') NOT NULL COMMENT '必修/专选/任选',
    suggested_term TINYINT UNSIGNED NOT NULL COMMENT '建议修读学期（1..12，大三上为5）',
    course_group   VARCHAR(60)      NULL     COMMENT '所属课组（如“数理二选一限选组”）',

    PRIMARY KEY (program_id, course_code),
    KEY ix_pc_term (program_id, suggested_term, course_attr),
    KEY ix_pc_course (course_code),
    CONSTRAINT fk_pc_program FOREIGN KEY (program_id)  REFERENCES program (program_id),
    CONSTRAINT fk_pc_course  FOREIGN KEY (course_code) REFERENCES course (course_code),
    CONSTRAINT ck_pc_term    CHECK (suggested_term BETWEEN 1 AND 12)
) ENGINE=InnoDB COMMENT='第2层：培养方案课程明细（M:N）';

-- ----------------------------------------------------------------------------
-- 第 3 层：开课教学班核心枢纽（3 张表）
-- ----------------------------------------------------------------------------

-- 6. 教学班表（排课、选课、考试共同围绕的核心枢纽）
CREATE TABLE teaching_section (
    section_id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    term_code          CHAR(11)          NOT NULL COMMENT '开课学期',
    course_code        VARCHAR(20)       NOT NULL COMMENT '对应课程库编号',
    section_no         VARCHAR(10)       NOT NULL COMMENT '课堂号，如 01、02',
    offering_kind      ENUM('PLANNED','PUBLIC_ELECTIVE') NOT NULL DEFAULT 'PLANNED'
                                                  COMMENT '计划内开课 / 全校公共选修',
    planned_capacity   SMALLINT UNSIGNED NULL     COMMENT '教务预期人数上限（NULL=纯由排课教室决定）',
    effective_capacity SMALLINT UNSIGNED NOT NULL DEFAULT 0
                                                  COMMENT '木桶联动生效选课上限（由有效排课教室最小座位数动态维护）',
    min_enrollment     SMALLINT UNSIGNED NULL     COMMENT '最低开课人数（公选课停开门槛）',
    enrolled_count     SMALLINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '当前已选人数（下游选课同步维护）',
    status             ENUM('DRAFT','SCHEDULED','OPEN','IN_PROGRESS','COMPLETED','CANCELLED')
                       NOT NULL DEFAULT 'DRAFT',

    UNIQUE KEY uq_ts_term_course_no (term_code, course_code, section_no),
    -- 供 course_schedule 复合外键 (section_id, term_code) 引用，锁死受控冗余列一致性
    UNIQUE KEY uq_ts_id_term        (section_id, term_code),
    KEY        ix_ts_term_status    (term_code, status),
    KEY        ix_ts_course_term    (course_code, term_code),

    CONSTRAINT fk_ts_term   FOREIGN KEY (term_code)   REFERENCES term (term_code),
    CONSTRAINT fk_ts_course FOREIGN KEY (course_code) REFERENCES course (course_code),

    CONSTRAINT ck_ts_planned_cap CHECK (planned_capacity IS NULL OR planned_capacity > 0),
    CONSTRAINT ck_ts_min_enroll  CHECK (
        (offering_kind = 'PUBLIC_ELECTIVE' AND min_enrollment IS NOT NULL AND min_enrollment >= 1)
        OR (offering_kind = 'PLANNED' AND min_enrollment IS NULL)
    ),
    CONSTRAINT ck_ts_enrolled_cap CHECK (
        status IN ('DRAFT', 'CANCELLED') OR enrolled_count <= effective_capacity
    ),
    CONSTRAINT ck_ts_active_has_cap CHECK (
        status NOT IN ('SCHEDULED', 'OPEN', 'IN_PROGRESS') OR effective_capacity > 0
    )
) ENGINE=InnoDB COMMENT='第3层：教学班（课堂）核心枢纽';

-- 7. 教学班授课教师表（支持主讲、合讲、实验辅讲、临时代课与双师共同录分）
CREATE TABLE section_teacher (
    section_id      BIGINT UNSIGNED NOT NULL,
    teacher_no      VARCHAR(20)     NOT NULL,
    role            ENUM('LEAD','CO_LEAD','LAB_INSTRUCTOR','SUBSTITUTE') NOT NULL COMMENT '授课角色',
    can_enter_score BOOLEAN         NOT NULL DEFAULT FALSE COMMENT '是否允许录入成绩（0/1）',

    PRIMARY KEY (section_id, teacher_no),
    KEY ix_st_teacher (teacher_no, section_id),
    CONSTRAINT fk_st_section FOREIGN KEY (section_id) REFERENCES teaching_section (section_id),
    CONSTRAINT fk_st_teacher FOREIGN KEY (teacher_no) REFERENCES teacher (teacher_no),
    CONSTRAINT ck_st_score_flag CHECK (can_enter_score IN (0, 1))
) ENGINE=InnoDB COMMENT='第3层：教学班授课教师团队';

-- 8. 教学班-行政班可选绑定表（按行政班拆班时挂入，体育/公选/随机分班课不插记录）
CREATE TABLE section_class (
    section_id BIGINT UNSIGNED NOT NULL,
    class_no   CHAR(10)        NOT NULL,
    bind_type  ENUM('MANDATORY','ELECTIVE_SCOPE') NOT NULL DEFAULT 'MANDATORY'
                               COMMENT 'MANDATORY=必修绑定（硬查撞课+座位数底线）；ELECTIVE_SCOPE=限班选修范围',

    PRIMARY KEY (section_id, class_no),
    KEY ix_sc_class (class_no, bind_type, section_id),
    CONSTRAINT fk_sc_section FOREIGN KEY (section_id) REFERENCES teaching_section (section_id),
    CONSTRAINT fk_sc_class   FOREIGN KEY (class_no)   REFERENCES admin_class (class_no)
) ENGINE=InnoDB COMMENT='第3层：教学班与行政班映射（可选M:N）';

-- ----------------------------------------------------------------------------
-- 第 4 层：排课落地与调停课（2 张表）
-- ----------------------------------------------------------------------------

-- 9. 排课安排表（规律融合 + 30位周次开关位图 + 受控冗余 term_code + 覆盖复合索引）
CREATE TABLE course_schedule (
    schedule_id        BIGINT UNSIGNED  AUTO_INCREMENT PRIMARY KEY,
    section_id         BIGINT UNSIGNED  NOT NULL,
    term_code          CHAR(11)         NOT NULL COMMENT '受控反范式冗余列，经复合外键与 teaching_section 强一致',
    teacher_no         VARCHAR(20)      NOT NULL COMMENT '本排课段实际授课教师（须属于本班 section_teacher）',
    room_code          VARCHAR(24)      NOT NULL COMMENT '上课教室/场地',
    segment_type       ENUM('THEORY','LAB') NOT NULL DEFAULT 'THEORY'
                                                 COMMENT '排课段性质：理论课 / 实验实践课（供学时自动对账）',
    required_room_type ENUM('ANY','GENERAL','MULTIMEDIA','LAB','SMART','SPORTS')
                       NOT NULL DEFAULT 'ANY'    COMMENT '本段对教室类型的要求',
    day_of_week        TINYINT UNSIGNED NOT NULL COMMENT '星期几（1=周一 .. 7=周日）',
    start_period       TINYINT UNSIGNED NOT NULL COMMENT '起始节次',
    end_period         TINYINT UNSIGNED NOT NULL COMMENT '结束节次',
    week_mask          INT UNSIGNED     NOT NULL COMMENT '30位周次开关位图：bit(w-1)=1 表示第 w 周上课',
    week_desc          VARCHAR(64)      NOT NULL COMMENT '可读周次文本，如 3-8,11-18周',
    status             ENUM('ACTIVE','CANCELLED') NOT NULL DEFAULT 'ACTIVE',

    -- 精准复合索引：等值过滤前缀 + 范围/位图覆盖列，支撑单表免回表冲突扫描
    KEY ix_cs_room_lookup    (term_code, status, room_code, day_of_week, start_period, end_period, week_mask),
    KEY ix_cs_teacher_lookup (term_code, status, teacher_no, day_of_week, start_period, end_period, week_mask),
    KEY ix_cs_section_status (section_id, status, segment_type, room_code),

    -- 复合外键 1：物理层锁死冗余列 term_code 与教学班学期 100% 一致
    CONSTRAINT fk_cs_section_term    FOREIGN KEY (section_id, term_code)
                                     REFERENCES teaching_section (section_id, term_code),
    -- 复合外键 2：物理层锁死授课教师必属本教学班已分配的授课团队
    CONSTRAINT fk_cs_section_teacher FOREIGN KEY (section_id, teacher_no)
                                     REFERENCES section_teacher (section_id, teacher_no),
    CONSTRAINT fk_cs_room            FOREIGN KEY (room_code)    REFERENCES classroom (room_code),
    CONSTRAINT fk_cs_start_period    FOREIGN KEY (start_period) REFERENCES period_time (period_no),
    CONSTRAINT fk_cs_end_period      FOREIGN KEY (end_period)   REFERENCES period_time (period_no),

    CONSTRAINT ck_cs_day          CHECK (day_of_week BETWEEN 1 AND 7),
    CONSTRAINT ck_cs_period_order CHECK (end_period >= start_period),
    -- 1 << 30 = 1073741824，限定最多使用 30 个教学周位
    CONSTRAINT ck_cs_week_mask    CHECK (week_mask > 0 AND week_mask < 1073741824),
    CONSTRAINT ck_cs_week_desc    CHECK (CHAR_LENGTH(TRIM(week_desc)) > 0)
) ENGINE=InnoDB COMMENT='第4层：排课安排表（按规律融合 + 位图周次）';

-- 10. 调停课申请与审批记录表（专属业务表，零稀疏字段）
CREATE TABLE schedule_adjustment (
    adjustment_id        BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    schedule_id          BIGINT UNSIGNED NOT NULL COMMENT '针对的原排课记录',
    applicant_teacher_no VARCHAR(20)     NOT NULL COMMENT '申请教师',
    change_type          ENUM('MOVE_ALL','MOVE_WEEKS','CANCEL_WEEKS','CHANGE_TEACHER')
                         NOT NULL        COMMENT '整体调课/部分周调课/部分周停课/换代课老师',
    affected_week_mask   INT UNSIGNED    NOT NULL COMMENT '受影响的原周次开关位图',
    new_room_code        VARCHAR(24)     NULL     COMMENT '调课后新教室',
    new_day_of_week      TINYINT UNSIGNED NULL    COMMENT '调课后新星期（1..7）',
    new_start_period     TINYINT UNSIGNED NULL    COMMENT '调课后新起始节次',
    new_end_period       TINYINT UNSIGNED NULL    COMMENT '调课后新结束节次',
    new_week_mask        INT UNSIGNED    NULL     COMMENT '调课后新周次位图（如第5周调到第17周）',
    new_week_desc        VARCHAR(64)     NULL     COMMENT '调课后新周次可读文本',
    new_teacher_no       VARCHAR(20)     NULL     COMMENT '新授课/代课教师',
    reason               VARCHAR(300)    NOT NULL COMMENT '调停课事由',
    status               ENUM('PENDING','APPROVED','REJECTED','WITHDRAWN') NOT NULL DEFAULT 'PENDING',
    reviewer_id          BIGINT UNSIGNED NULL     COMMENT '审批人账户',
    review_opinion       VARCHAR(300)    NULL     COMMENT '审批意见',
    created_at           DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    reviewed_at          DATETIME(3)     NULL,

    KEY ix_sa_queue    (status, created_at, adjustment_id),
    KEY ix_sa_schedule (schedule_id, status),

    CONSTRAINT fk_sa_schedule     FOREIGN KEY (schedule_id)          REFERENCES course_schedule (schedule_id),
    CONSTRAINT fk_sa_applicant    FOREIGN KEY (applicant_teacher_no) REFERENCES teacher (teacher_no),
    CONSTRAINT fk_sa_new_room     FOREIGN KEY (new_room_code)        REFERENCES classroom (room_code),
    CONSTRAINT fk_sa_new_start    FOREIGN KEY (new_start_period)     REFERENCES period_time (period_no),
    CONSTRAINT fk_sa_new_end      FOREIGN KEY (new_end_period)       REFERENCES period_time (period_no),
    CONSTRAINT fk_sa_new_teacher  FOREIGN KEY (new_teacher_no)       REFERENCES teacher (teacher_no),
    CONSTRAINT fk_sa_reviewer     FOREIGN KEY (reviewer_id)          REFERENCES user_account (account_id),

    CONSTRAINT ck_sa_affected_mask CHECK (affected_week_mask > 0 AND affected_week_mask < 1073741824),
    CONSTRAINT ck_sa_new_day       CHECK (new_day_of_week IS NULL OR new_day_of_week BETWEEN 1 AND 7),
    CONSTRAINT ck_sa_new_period    CHECK (
        (new_start_period IS NULL AND new_end_period IS NULL)
        OR (new_start_period IS NOT NULL AND new_end_period IS NOT NULL AND new_end_period >= new_start_period)
    ),
    CONSTRAINT ck_sa_new_mask      CHECK (
        new_week_mask IS NULL OR (new_week_mask > 0 AND new_week_mask < 1073741824)
    ),
    CONSTRAINT ck_sa_reason        CHECK (CHAR_LENGTH(TRIM(reason)) > 0),
    CONSTRAINT ck_sa_payload_type  CHECK (
        (change_type = 'CANCEL_WEEKS'
            AND new_room_code IS NULL AND new_day_of_week IS NULL
            AND new_start_period IS NULL AND new_end_period IS NULL
            AND new_week_mask IS NULL AND new_teacher_no IS NULL)
        OR (change_type = 'CHANGE_TEACHER'
            AND new_teacher_no IS NOT NULL
            AND new_room_code IS NULL AND new_day_of_week IS NULL
            AND new_start_period IS NULL AND new_end_period IS NULL
            AND new_week_mask IS NULL)
        OR (change_type = 'MOVE_ALL'
            AND new_room_code IS NOT NULL AND new_day_of_week IS NOT NULL
            AND new_start_period IS NOT NULL AND new_end_period IS NOT NULL)
        OR (change_type = 'MOVE_WEEKS'
            AND new_room_code IS NOT NULL AND new_day_of_week IS NOT NULL
            AND new_start_period IS NOT NULL AND new_end_period IS NOT NULL
            AND new_week_mask IS NOT NULL)
    ),
    CONSTRAINT ck_sa_review_state CHECK (
        (status IN ('PENDING', 'WITHDRAWN') AND reviewer_id IS NULL AND reviewed_at IS NULL)
        OR (status IN ('APPROVED', 'REJECTED') AND reviewer_id IS NOT NULL AND reviewed_at IS NOT NULL)
    )
) ENGINE=InnoDB COMMENT='第4层：排课专属调停课申请与审批表';
