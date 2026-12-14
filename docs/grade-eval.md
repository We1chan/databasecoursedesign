# 成绩与评教模块（含专属申请与审批）数据库重构设计说明

> **本文件已作废（2026-12-14）**：正式文档以 `submit/` 下的三份 Word 为准（`01-需求分析文档.docx`、`02-系统设计文档.docx`、`03-数据库测试与优化报告.docx`）。本文件只作历史留档，内容不再同步，与 Word 不一致时以 Word 为准。

> **适用环境**：MySQL 8.0.16+ / InnoDB / `utf8mb4`（实测版本：MySQL 8.0.46）
>
> **覆盖范围**：成绩录入与暂存提交、北邮四分制 GPA 与多记分制核算、正考/补考/重修 1:N 成绩管理、学生查卷复核申请、教师成绩更正审批与不可篡改追责日志、评教批次时间窗管理、实时待评清单、五道评教安检防线、教师匿名汇总、教务后 10% 教师查询、以及跨模块“先评教后查成绩”实时闸门
>
> **上游依赖**：v2 正式主干 `sql/00-base-schema.sql`～`sql/04-course-views.sql`（不修改任何上游基表定义）

---

## 一、模块定位与总体架构（2 大模块 6 张核心表）

本设计严格落实 2026-12-08 课程设计评审意见，将旧版分散的 20 余张表及泛化审核表收敛为 **6 张高内聚业务表**（成绩 4 张 + 评教 2 张），并顺着主干 `sql/06-*`、`sql/07-*` 编号向后零冲突挂载。

```mermaid
flowchart TB
    subgraph UP["上游 v2 主干依赖（只读引用，零改动）"]
        EN["enrollment 选课记录<br/>(enrollment_id, section_id, student_no, state)"]
        ST["section_teacher 授课团队<br/>(section_id, teacher_no, role, can_enter_score)"]
        TS["teaching_section / term / course / user_account"]
    end

    subgraph G["06 成绩管理模块（4 张表）"]
        GR["1. grade 成绩主表<br/>(锚定 enrollment 1:N，含平时/期中/期末/总评/GPA/学分快照/version_no)"]
        GRR["2. grade_review_request 学生查卷复核单<br/>(直连 grade_id，学生发起 -> 教师核查办结)"]
        GCR["3. grade_change_request 教师成绩更正申请单<br/>(直连 grade_id，生成列唯一键防重复待审 + 乐观锁)"]
        GCL["4. grade_change_log 成绩更正追责日志<br/>(仅审批生效时写入，触发器锁死永久不可改删)"]
        GR --> GRR
        GR --> GCR
        GCR --> GCL
    end

    subgraph E["07 评教管理模块（2 张表 + 4 实时视图）"]
        EB["5. eval_batch 评教批次<br/>(学期时间窗 opens_at/closes_at，关闭后不可重开)"]
        EV["6. evaluation 评教记录<br/>(合并得分与 4 项指标 + STORED total_score)"]
        EB --> EV
    end

    EN -->|"1:N 正考/补考/重修"| GR
    EN -->|"选课资格锚点"| EV
    ST -->|"复合外键锁死任课教师"| EV
    ST -. "can_enter_score=1 校验" .-> GR
    GR & EV -. "跨模块实时闸门" .-> VSG["v_student_grade 先评教后查成绩视图"]
```

---

## 二、正式部署文件清单与执行顺序

按以下顺序执行即可完成从上游主干到成绩、评教及仿真数据的全量部署（`06-grade-*` 完全不依赖 `07-eval-*`，无循环依赖）：

| 顺序 | 文件 | 职责说明 |
|---:|---|---|
| 1–5 | `sql/00-base-schema.sql` ～ `sql/04-course-views.sql` | 上游基础实体、课程排课主干与选课占位表 `enrollment` |
| 6 | `sql/06-grade-schema.sql` | **成绩 4 表 DDL**（`grade`、`grade_change_request`、`grade_review_request`、`grade_change_log`）及 `CHECK`、生成列防重唯一键与复合索引 |
| 7 | `sql/06-grade-routines.sql` | 2 个北邮 GPA/及格函数 + 7 个底层防线触发器 + 5 个事务存储过程 |
| 8 | `sql/06-grade-views.sql` | 4 张独立成绩视图：`v_teacher_grade_roster`、`v_course_grade_distribution`、`v_student_best_grade`、`v_student_failed_courses` |
| 9 | `sql/07-eval-schema.sql` | **评教 2 表 DDL**（`eval_batch`、`evaluation`）及 4 指标 `STORED` 生成列总分与覆盖索引 |
| 10 | `sql/07-eval-routines.sql` | 4 个底层防线触发器（五道评教安检 + 批次关闭锁）+ 3 个事务存储过程 |
| 11 | `sql/07-eval-views.sql` | 4 张实时视图：`v_student_pending_eval`、`v_teacher_eval_summary`、`v_eval_bottom_decile`、跨模块 `v_student_grade` |
| 12 | `sql/seed/01-bupt-2026-autumn.sql` | 上游 2026 秋北邮软工大三上仿真课表数据 |
| 13 | `sql/seed/02-grade-eval-seed.sql` | 成绩（多记分制/补考/更正闭环）与评教（10 位教师样本/双师合讲闸门）仿真数据 |
| 14 | `tests/grade_eval/run_verify.py` | 零第三方依赖自动化验收脚本（24 项业务流转与 MySQL 原生报错拦截测试） |
| 15 | `tests/grade_eval/run_benchmark.py` | 万级规模（12,000 行选课/成绩/评教 vs 48,000 行传统拆表）`EXPLAIN ANALYZE` 压测脚本 |
| 16 | `tests/grade_eval/benchmark_result.txt` | MySQL 8.0.46 实测对比数据与原始执行计划留档 |

---

## 三、相对旧版评审意见的精简与重构对照

针对评审阶段指出的“过度拆表、关联错位、统一泛化审核表语义失真”问题，逐项重构如下：

| 评审意见要点 | 旧版设计问题 | 新版落地设计 |
|---|---|---|
| 成绩锚定选课，而非考试 | 成绩挂在排考/登记单下，无法覆盖无考试的课程设计、实验、体育课 | `grade.enrollment_id` 直接外键指向 `enrollment(enrollment_id)`，脱离考试依赖 |
| 正常 1:1 可合表，但补考形成 1:N | 未区分正考/补考多次记录与最终有效成绩口径 | `grade` 独立成表，唯一键 `(enrollment_id, exam_type, attempt_no)` 支持正考+补考+重修；通过 `v_student_best_grade` 与 `v_student_failed_courses` 自动取通过且最高分记录 |
| `grade_sheet` 与 `grade` 不必拆表 | 冗余维护成绩登记单主表与明细表、以及无业务的 `grade_sheet_log` | 合并为单张 `grade` 表，删除 `grade_sheet`、`grade_sheet_log`、`grade_component`、`grade_item`、`grade_scale`、`gpa_rule` |
| 成绩更正必须留痕追责 | 原逻辑散落在通用 `request` 表，字段稀疏且难以建立强外键 | 拆分专属 `grade_change_request`（教务审批）与 `grade_review_request`（学生查卷），均直接外键指向 `grade(grade_id)`；审批生效同步写入不可改删的 `grade_change_log` |
| 待评对象由选课查出，不建评教对象表 | 物化 `eval_target` / `eval_assignment` 两张冗余表，学生退补选易漂移 | 彻底删除 `eval_target` / `eval_assignment`，通过 `v_student_pending_eval` 实时计算 `enrollment × section_teacher − evaluation` |
| 评教按批次开放才建批次中介表 | 批次控制逻辑与问卷、指标多表耦合 | 保留精简 `eval_batch` 控制学期开放时间窗 `[opens_at, closes_at)`，触发器锁死已关闭批次不可重开 |
| 评教得分与明细合并，不拆多层结果表 | `evaluation` + `eval_answer` + `eval_result` + `eval_indicator_result` 4 表膨胀 | 合并为单张 `evaluation` 表（4 项指标列 + `STORED` 生成列 `total_score`），汇总与后 10% 均通过实时视图计算 |

---

## 四、核心表数据字典（6 张核心表）

| 模块 | 表名 | 主键 / 唯一键 | 核心外键与设计要点 |
|---|---|---|---|
| 成绩 | `grade` | PK: `grade_id`<br>UQ: `(enrollment_id, exam_type, attempt_no)` | 外键 `enrollment_id`、`entered_by`；支持 `PERCENT`/`FIVE_LEVEL`/`TWO_LEVEL` 三种记分制与 `NORMAL`/`ABSENT`/`CHEAT`/`DEFERRED`/`VIOLATION` 标记；含 `credits_snapshot` 学分快照与 `version_no` 乐观锁；`CHECK` 约束锁死记分制与载荷字段严格一致 |
| 成绩 | `grade_review_request` | PK: `review_id`<br>UQ: `(grade_id, active_guard)` | 专属学生查卷复核单，外键直连 `grade_id`、`student_no`、`handler_teacher_no`；虚拟生成列 `active_guard = IF(status='PENDING', 1, NULL)` 物理防止同一成绩存在多条待处理复核 |
| 成绩 | `grade_change_request` | PK: `request_id`<br>UQ: `(grade_id, active_guard)` | 专属教师成绩更正申请单，记录 `expected_version` 乐观锁快照、原分与新分、教务审批人 `reviewer_id`；`active_guard` 防止并发重复提交待审更正 |
| 成绩 | `grade_change_log` | PK: `log_id`<br>UQ: `request_id` | 成绩更正追责审计日志，记录 `teacher_no`、`reviewer_id`、变更前后版本/总评/GPA 及原因；触发器禁止一切 `UPDATE` / `DELETE` |
| 评教 | `eval_batch` | PK: `batch_id`<br>UQ: `(term_code, batch_name)` | 按学期划分的评教批次中介表，`CHECK (closes_at > opens_at)`；触发器保证 `CLOSED` 态不可重开、不可改时间 |
| 评教 | `evaluation` | PK: `eval_id`<br>UQ: `(batch_id, enrollment_id, teacher_no)` | 锚定 `enrollment_id` 与复合外键 `(section_id, teacher_no) -> section_teacher`；内含 4 项指标（态度/内容/方法/效果，0..100）及 `STORED` 生成列 `total_score`；配覆盖索引 `ix_eval_batch_teacher` 与反连接索引 `ix_eval_enroll_batch` |

---

## 五、MySQL 8.0 原生防线、业务入口与视图

### 1. 成绩模块底层防线与业务过程
- **北邮四分制 GPA 公式（`fn_calc_bupt_gpa`）**：
  - 百分制 $\ge 60$ 分：$\text{GPA} = \operatorname{ROUND}(4.00 - 3 \times (100 - x)^2 / 1600,\ 2)$（例如 $89 \to 3.77$，$95 \to 3.95$），$< 60$ 分为 $0.00$；
  - 五级制：优 $4.00$ / 良 $3.50$ / 中 $2.50$ / 及格 $1.50$ / 不及格 $0.00$；
  - 二级制：合格 $3.00$ / 不合格 $0.00$；缺考/违纪/舞弊/缓考一律 $0.00$。
- **底层触发器防线**：
  - `trg_grade_bi`：拦截已退选（`DROPPED`）录分；校验录分教师在 `section_teacher` 中具有 `can_enter_score = 1`（自动拦截实验辅讲 `can_enter_score=0` 与临时代课 `SUBSTITUTE`）。
  - `trg_grade_bu` / `trg_grade_bd`：已提交（`SUBMITTED`）成绩严禁绕过审批直接 `UPDATE` 或 `DELETE`，仅允许 `sp_approve_grade_change` 内部授信通道修改。
  - `trg_grade_review_req_bi` / `trg_grade_change_req_bi`：校验仅本人可查卷、仅本班授权录分教师可提更正、且目标成绩必须已提交。
  - `trg_grade_change_log_bu` / `trg_grade_change_log_bd`：追责审计日志永久只增不改不删。
- **业务存储过程**：`sp_upsert_grade`、`sp_submit_grade_review`、`sp_handle_grade_review`、`sp_request_grade_change`、`sp_approve_grade_change`（单事务校验管理员身份与 `expected_version` 乐观锁，失败整笔回滚）。

### 2. 评教模块五道安检防线与匿名策略
- **五道评教触发器防线（`trg_evaluation_bi`，直插表同样生效）**：
  1. 选课归属一致：`enrollment.section_id = evaluation.section_id`（杜绝拿 A 课选课 ID 冒评 B 课）；
  2. 选课有效：`enrollment.state IN ('ENROLLED', 'COMPLETED')`（已退选不可评）；
  3. 学期一致：`teaching_section.term_code = eval_batch.term_code`；
  4. 批次开放且在时间窗内：`status = 'OPEN'` 且 `opens_at <= submitted_at < closes_at`；
  5. 教师合法：`section_teacher` 存在且 `role <> 'SUBSTITUTE'`（临时代课不纳入正式评教）。
- **匿名性与不可篡改**：
  - `evaluation` 通过 `enrollment_id` 在数据库内部完成资格校验与唯一性去重（`uq_eval_once`）；
  - 面向教师与教务开放的汇总视图 `v_teacher_eval_summary` 与 `v_eval_bottom_decile` **不包含 `student_no`、`student_name`、`enrollment_id` 任何学生标识列**，在数据库视图层物理隔离身份信息；
  - `trg_evaluation_bu` / `trg_evaluation_bd` 锁死已提交评教记录不可修改、不可删除。
- **“先评教后查成绩”实时闸门（`v_student_grade`）**：
  - 批次处于 `OPEN` 状态时，学生必须完成该学期全部在修教学班下**所有非临时代课教师**（包括双师合讲课的每一位教师）的评教，方可实时查看该学期已提交成绩；
  - 批次关闭（`CLOSED`）后，已截止的评教不可再补评，同时查分闸门自动解封，避免未评学生永久无法查成绩的业务死锁。

---

## 六、MySQL 8.0.46 实测验证与万级性能压测

### 1. 24 项自动化全流程与原生报错拦截验收

运行 `python3 tests/grade_eval/run_verify.py`，24/24 项测试在 MySQL 8.0.46 上 100% 通过，关键原生拦截实测如下：

| 场景类别 | 实测验证项 | MySQL 8.0.46 原生响应 |
|---|---|---|
| 成绩公式与 1:N | 百分制 `89 -> 3.77`、正考 `52` + 补考 `68` 自动移出不及格名单、双师合录五级制 | `PASS #01 ~ #03` 全通过 |
| 录分权限与边界 | 退选学生录分 / 实验辅讲(`can_enter_score=0`) / 临时代课 / 105 分越界 | `ERROR 1644 (45000)` 触发器中文拦截 & `ERROR 3819` (`ck_grade_scores_range`) |
| 防篡改与更正审批 | 直改/直删已提交成绩、重复待审、非管理员审批、乐观锁版本冲突回滚、改删日志 | `ERROR 1062` (`uq_gcr_one_pending`) & `ERROR 1644` 拦截 + 事务自动回滚 |
| 评教五道安检 | 未选课/跨班 ID 直插表、退选评教、临时代课评教、时间窗前后、重复评教、改删评教 | `ERROR 1644` 五道安检逐项拦截 & `ERROR 1062` (`uq_eval_once`) |
| 查分闸门与匿名统计 | 双师课 `SE3005` 漏评 `T1005` 成绩隐藏，补评瞬间解锁 4 门；匿名视图零学号；后 10% 命中 `T1006` | `PASS #21 ~ #24` 全通过，关闭批次不可重开 |

### 2. 万级规模 `EXPLAIN ANALYZE` 性能对比（12,000 选课/成绩/评教 vs 48,000 拆表明细）

实测原始执行计划详见 `tests/grade_eval/benchmark_result.txt`（20 轮重复采样，3 组优化前后结果集 100% 一致）：

| 对比实验 | 中位耗时 | P95 耗时 | 引擎扫描行数 | 相对提速 | 核心优化机制 |
|---|---:|---:|---:|---:|---|
| 实验 1A · 教师评教汇总（传统拆表 `legacy_eval_answer` 48,000 行 JOIN） | 38.950 ms | 45.000 ms | 60,000 | 1.0x | 需扫描头表再 12,000 次回查 48,000 行明细 |
| 实验 1B · 教师评教汇总（合表 + `STORED total_score` + 覆盖索引 `ix_eval_batch_teacher`） | **2.920 ms** | **3.090 ms** | **12,000** | **13.3x** | 合表免 JOIN + `Covering index lookup` 全程免回表 |
| 实验 2A · 先评教后查成绩（无二级索引全表扫描） | 56.650 ms | 58.600 ms | 108,136 | 1.0x | `grade` 与 `evaluation` 双重全表扫描 |
| 实验 2B · 先评教后查成绩（`v_student_grade` + 唯一键 `uq_eval_once` 反连接） | **0.340 ms** | **0.432 ms** | **96** | **166.9x** | `Single-row covering index lookup` 亚毫秒级判定 |
| 实验 3A · 单教学班正考分段统计（无二级索引全表扫描） | 12.100 ms | 13.100 ms | 12,000 | 1.0x | 全表扫 `grade` 后逐行回查 `enrollment` |
| 实验 3B · 单教学班正考分段统计（`ix_enroll_section_state` + `uq_grade_enroll_attempt`） | **0.471 ms** | **1.020 ms** | **400** | **25.7x** | 选课覆盖索引驱动 + 成绩唯一键范围查找 |

---

## 七、答辩核心问答速览

1. **为什么成绩不挂在考试表上，而是锚定选课表 `enrollment`？**
   - 考试表不包含全量学生选课关系，且课程设计、实验、体育等考核课不存在统一笔试；挂在 `enrollment` 上才能自然覆盖所有课程。
2. **成绩和选课大多是一对一，为什么还要单独建 `grade` 表？**
   - 正考不及格后的补考、重修会使一条选课记录对应多条成绩（1:N），同时还要存储平时/期中/期末分项、记分制、学分快照和状态机，独立建表并配合 `(enrollment_id, exam_type, attempt_no)` 唯一键兼顾规范性与扩展性。
3. **为什么删除 `eval_target` 评教对象表和 `eval_answer` 明细表？**
   - 待评名单本质是“有效选课 × 正式授课教师 − 已评记录”，由 `v_student_pending_eval` 实时查询得出，避免退补选数据漂移；评教得分与 4 项指标合并到 `evaluation` 表并用 `STORED` 生成列自动维护总分，在万级压测中将全校教师汇总从 38.95 ms 降至 2.92 ms（提速 13.3 倍）。
4. **评教如何同时保证“只有选课学生能评、不可重复评”和“对教师匿名”？**
   - 写入层通过 `enrollment_id` 触发器校验选课归属与唯一键 `uq_eval_once` 防重复；展示层对教师仅开放 `v_teacher_eval_summary` 聚合视图，视图定义中彻底剔除学号、姓名与选课 ID。
5. **如何防止老师或程序绕过审批直接修改已提交成绩？**
   - `trg_grade_bu` / `trg_grade_bd` 在数据库引擎层锁死已提交成绩的直接 `UPDATE`/`DELETE`，唯一合法路径是走 `grade_change_request` 并由管理员调用 `sp_approve_grade_change` 在单事务内配合乐观锁更新成绩并落入不可篡改的 `grade_change_log`。
