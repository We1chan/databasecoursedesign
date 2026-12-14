# 课程管理模块（除选课外）数据库重构设计说明

> **本文件已作废（2026-12-14）**：正式文档以 `submit/` 下的三份 Word 为准（`01-需求分析文档.docx`、`02-系统设计文档.docx`、`03-数据库测试与优化报告.docx`）。本文件只作历史留档，内容不再同步，与 Word 不一致时以 Word 为准。

> **适用环境**：MySQL 8.0.16+ / InnoDB / `utf8mb4`（实测版本：MySQL 8.0.46）
>
> **覆盖范围**：学年学期、节次作息、全校课程库、培养方案与方案课程、教学班（课堂）、授课教师团队、行政班绑定、排课安排、调停课审批闭环、角色视图与学时自动对账
>
> **关联议题**：[#17](https://github.com/We1chan/databasecoursedesign/issues/17) ｜ **开发分支**：`refactor/course-management`

---

## 一、模块定位与总体架构（4 层 10 张核心表）

本模块直接部署于仓库正式主干 `sql/`，作为全组教务数据库 v2 的上游核心底座。`sql/00-base-schema.sql` 维护全组共享的基础实体表，`sql/01-course-schema.sql`～`sql/04-course-views.sql` 落地完整的课程管理与排课体系；选课、排考、成绩、评教与毕设模块顺着 `sql/` 编号向后接入即可完成全组总装。

```mermaid
flowchart TB
    subgraph L1["第 1 层：时间刻度（2 张表）"]
        TERM["1. term 学年学期"]
        PT["2. period_time 节次作息 (1..14)"]
    end

    subgraph L2["第 2 层：培养方案与课程库（3 张表）"]
        PROG["3. program 培养方案<br/>(专业 × 入学年级)"]
        PC["4. program_course 方案课程 (M:N)<br/>(必修/选修、建议学期、课组)"]
        COURSE["5. course 全校课程库<br/>(一码一规格：学分 + 理论/实验学时)"]
        PROG --- PC --- COURSE
    end

    subgraph L3["第 3 层：开课教学班核心枢纽（3 张表）"]
        TS["6. teaching_section 教学班<br/>(planned_capacity + 木桶联动 effective_capacity)"]
        ST["7. section_teacher 授课教师团队<br/>(LEAD/CO_LEAD/LAB_INSTRUCTOR/SUBSTITUTE + 录分开关)"]
        SC["8. section_class 行政班绑定 (可选 M:N)<br/>(MANDATORY 必修绑定 / ELECTIVE_SCOPE 限班选修)"]
        TS --- ST
        TS -.- SC
    end

    subgraph L4["第 4 层：排课落地与调停课（2 张表）"]
        CS["9. course_schedule 排课安排<br/>(规律融合 + 30位 week_mask + 分段教室类型 + 受控冗余 term_code)"]
        ADJ["10. schedule_adjustment 调停课申请与审批<br/>(整体调课 / 部分周拆周调课 / 停课 / 临时代课)"]
        CS --> ADJ
    end

    TERM & COURSE --> TS
    ST & PT --> CS
    TS -. "下游消费" .-> DOWN["选课模块 enrollment / 排考模块 exam"]
```

---

## 二、正式部署文件清单与执行顺序

| 顺序 | 文件 | 职责说明 |
|---:|---|---|
| 1 | `sql/00-base-schema.sql` | 9 张全组公共基础表（`department`、`major`、`admin_class`、`student`、`teacher`、`campus`、`timetable_break`、`classroom`、`user_account`） |
| 2 | `sql/01-course-schema.sql` | **核心 4 层 10 张表 DDL**、30 条外键、33 条 `CHECK` 约束、生成列与 3 组复合索引 |
| 3 | `sql/02-selection-schema.sql`、`sql/02-selection-routines.sql` | 选课模块 5 张表与触发器、存储过程、视图（见 [selection.md](selection.md)），`enrolled_count` 由选课触发器维护 |
| 4 | `sql/03-course-routines.sql` | 2 个位图工具函数 + 9 个底层防线触发器 + 8 个存储过程（含 5 个业务入口与 3 个共享校验/同步过程） |
| 5 | `sql/04-course-views.sql` | 4 张视图：`v_admin_schedule_overview`、`v_teacher_timetable`、`v_student_timetable`、`v_section_hours_audit` |
| 6 | `sql/seed/01-bupt-2026-autumn.sql` | 基于 2026 秋大三上真实软工课表的正式仿真数据（5 个行政班 150 名学生、11 门课程、多类典型排课） |
| 7 | `tests/course_management/run_verify.py` | 零第三方依赖一键自动化验收脚本（16 项全流程与 MySQL 原生中文报错拦截 + 5 项 PR #18 评审回归，含并发双会话） |
| 8 | `tests/course_management/run_benchmark.py` | 10,000 条仿真排课数据（对比 140,000 行传统周次展开子表）`EXPLAIN ANALYZE` 实测脚本 |
| 9 | `tests/course_management/benchmark_result.txt` | MySQL 8.0.46 实测对比结果与原始执行计划留档 |

---

## 三、核心表数据字典（10 张核心表）

| 层级 | 表名 | 主键 / 唯一键 | 核心外键与设计要点 |
|---|---|---|---|
| 第 1 层 | `term` | PK: `term_code`<br>UQ: `current_guard` | 虚拟生成列 `current_guard = IF(is_current, 1, NULL)` 配唯一键，物理层保证全表至多 1 个当前学期 |
| 第 1 层 | `period_time` | PK: `period_no` | 1..14 节标准作息刻度，`CHECK (end_time > start_time)` |
| 第 2 层 | `course` | PK: `course_code` | 方案 A「一码一规格」，学分与 `lecture_hours`、`lab_hours` 绑定课程号；存储生成列 `total_hours = lecture_hours + lab_hours` |
| 第 2 层 | `program` | PK: `program_id`<br>UQ: `(major_code, entry_year)` | 每个专业每个入学年级对应一套培养方案 |
| 第 2 层 | `program_course` | PK: `(program_id, course_code)` | 培养方案与课程库 M:N 桥梁，记录 `course_attr`、`suggested_term`、`course_group` |
| 第 3 层 | `teaching_section` | PK: `section_id`<br>UQ: `(term_code, course_code, section_no)`<br>UQ: `(section_id, term_code)` | 排课与选课的共同枢纽；区分 `planned_capacity` 与木桶联动 `effective_capacity`；`OPEN/SCHEDULED` 态硬约束 `effective_capacity > 0` 且 `enrolled_count <= effective_capacity` |
| 第 3 层 | `section_teacher` | PK: `(section_id, teacher_no)` | 授课团队多对多映射，含 `role`（`LEAD`/`CO_LEAD`/`LAB_INSTRUCTOR`/`SUBSTITUTE`）与录分权限开关 `can_enter_score` |
| 第 3 层 | `section_class` | PK: `(section_id, class_no)` | 可选行政班绑定（`MANDATORY` 必修绑定 / `ELECTIVE_SCOPE` 限班选修）；不按行政班分班的体育、公选课留空 |
| 第 4 层 | `course_schedule` | PK: `schedule_id` | 复合外键 `(section_id, term_code)` 锁死受控冗余学期；复合外键 `(section_id, teacher_no)` 锁死授课老师必属本班团队；`week_mask` 30 位周次位图 + `week_desc` 可读文本；`segment_type`（`THEORY`/`LAB`）+ `required_room_type` |
| 第 4 层 | `schedule_adjustment` | PK: `adjustment_id` | 专属调停课表，按 `MOVE_ALL` / `MOVE_WEEKS` / `CANCEL_WEEKS` / `CHANGE_TEACHER` 严格 `CHECK` 载荷字段，零稀疏空洞 |

---

## 四、核心设计权衡（为什么这样设计？）

1. **培养方案 ↔ 课程库：为什么采用 M:N +「一码一规格」而非 1:N？**
   - 参考国内高校主流教务系统（如强智教务）规范：全校维护统一课程库，**同名但学分/学时不同的课程分配不同课程编号**（如软工 3 学分 `SE3002` 与信工 2 学分 `CS2001B` 同名《计算机网络》），避免毕业审核、重修与成绩单学分口径打架；
   - 培养方案与课程库保持 **M:N**，跨年级（如 2024 级与 2025 级软工共享 `SE3001`《软件工程理论》）无需重复抄录课程档案，而不同方案下的必修/选修属性、建议修读学期、课组归属落在 `program_course` 联系上。
2. **为什么保留 `section_teacher` 与 `section_class`，同时合并掉周次子表与排课教师子表？**
   - `section_teacher` 承载真实教学分工（如《计算机网络》主讲+实验辅讲、《数据库课设》双师共同录分 `can_enter_score = 1`），且为 `course_schedule` 提供复合外键 `(section_id, teacher_no)` 防止排入无关教师；
   - `section_class` 表达教学班（01/02 课堂）与行政班（软工 1~5 班）的 M:N 关系，避免在教学班塞逗号字符串破坏 1NF 和外键/索引能力；不按行政班拆班的课程（如《太极拳》）不插记录，保持弹性；
   - `course_schedule` 将同一规律的多周上课融合成 1 条记录，用 30 位 `INT UNSIGNED week_mask` 替代传统 16 倍膨胀的 `schedule_week` 子表，周次重叠判断降维为 `(a.week_mask & b.week_mask) <> 0`，停课/单周调课仅需按位清零与拆分，无需拆碎原记录。
3. **教室类型为何挂在 `course_schedule` 而非 `teaching_section`？**
   - 同一教学班常存在“理论段用多媒体大教室（如 N208）、实验段去机房（如 LAB308/LAB314）”的混合需求。将 `segment_type` 与 `required_room_type` 下沉到排课段后，每段独立校验教室类型，并支持 `MULTIMEDIA` 向上兼容 `SMART` 智慧教室。
4. **木桶联动容量与必修人数底线（先排后选）**
   - 选课名额上限 `effective_capacity` 不再写死常量，而是由触发器自动联动为 `LEAST(planned_capacity, MIN(classroom.seat_count))`；
   - 排课阶段对绑定 `MANDATORY` 的行政班硬性校验教室座位数不得小于在读总人数；选课开始后若换小教室导致 `effective_capacity < enrolled_count`，数据库原生拒绝。
5. **`BIT_COUNT(week_mask)` 理论/实验学时自动对账**
   - 利用 MySQL 原生 `BIT_COUNT(week_mask) * (end_period - start_period + 1)` 分别累计 `THEORY` 与 `LAB` 学时，在 `teaching_section` 从 `DRAFT` 发布至 `SCHEDULED` 时强制校验与 `course.lecture_hours`、`course.lab_hours` 精确一致。
6. **有意识的受控反范式（`course_schedule.term_code`）**
   - 按 3NF，`term_code` 函数依赖于 `section_id`。我们在 `course_schedule` 上显式冗余 `term_code`，并**通过复合外键 `(section_id, term_code) REFERENCES teaching_section(section_id, term_code)` 从物理层彻底杜绝更新异常**；再配以覆盖复合索引 `ix_cs_room_lookup` 和 `ix_cs_teacher_lookup`，让高频冲突扫描摆脱多表 JOIN 与回表。

---

## 五、MySQL 8.0 原生硬约束与业务入口清单

### 1. 排课 5 道安检关（触发器层兜底，直连 MySQL 写表同样拦截）
- **并发串行化（前置）**：校验开始前按“教学班 → 教室 → 教师 → 必修行政班”的固定顺序对资源行加 `FOR UPDATE` 排他锁，后续冲突查询、木桶最小座位数重算及必修绑定人数统计一律使用 `FOR SHARE` 当前读；两个事务争用同一教学班、教室、教师或行政班时，后到者会等待先到者提交并读到其最新已提交数据，在 `REPEATABLE READ` 下也不会读到旧快照。
- **安检关 1（基础合法性）**：教学班状态不可为结课/停开；周次位图不超出学期 `week_count`；教师与教室处于启用态；教室类型满足本段要求；本段连排时间跨度不得与教室所在校区的午休窗口（`timetable_break`，校本部/沙河 12:15–13:00，即禁止第 5–6 节连排）重叠；必修行政班在读总人数不超教室座位数；木桶重算后不低于当前已选人数。
- **安检关 2（教室互斥）**：同学期、同星期、周次位图按位与非零、节次重叠时，同一教室严禁重叠（禁止双师同堂）。
- **安检关 3（教师互斥）**：同一教师在同一时段不能分身两处授课。
- **安检关 4（教学班自冲突 + 必修行政班冲突）**：同一教学班自身多段不重叠；共享 `MANDATORY` 行政班的不同教学班不撞课。
- **安检关 5（已选学生冲突）**：`enrolled_count > 0` 时调整排课，校验已选且未免听学生不与其他在修课程撞车。
- **教学班写入路径**：新建教学班只能为 `DRAFT` 且 `enrolled_count = 0`，`effective_capacity` 强制归零；任何对 `planned_capacity` 或 `effective_capacity` 的改写都按木桶规则重算（不可手填）；`COMPLETED` 为终态不可回退、`DRAFT`/`CANCELLED` 不可跳过排课直接结课，所有向 `SCHEDULED`/`OPEN`/`IN_PROGRESS` 的状态转换均强制校验主讲教师与 `BIT_COUNT` 学时排齐。
- **行政班绑定路径**：新增 `MANDATORY` 绑定或把已有绑定改为 `MANDATORY`（含改挂其他教学班/行政班）时，统一由 `sp_validate_class_binding` 复核座位数底线与必修撞课。
- **调停课审批**：`sp_approve_adjustment` 的审批决定必须为非空的 `APPROVED` / `REJECTED`，`NULL` 直接拒绝且不改动课表。

### 2. 存储过程与视图一览
- **函数**：`fn_make_week_mask(start, end, mode)`、`fn_format_week_mask(mask)`
- **业务存储过程**：`sp_generate_sections_from_program`、`sp_assign_schedule`、`sp_publish_section`、`sp_approve_adjustment`（单事务 4 类调停课，冲突整笔回滚，临时代课自动补入 `section_teacher` 为 `SUBSTITUTE` 且不可录分）、`sp_recommend_rooms`（排除撞车教室，按座位数升序优先推荐最贴合空教室）
- **4 张视图**：`v_admin_schedule_overview`、`v_teacher_timetable`、`v_student_timetable`、`v_section_hours_audit`

---

## 六、实测验证与万级查询优化结果（MySQL 8.0.46）

### 1. 功能与原生报错拦截验收（`run_verify.py`）
- **运行结果**：**21 / 21 项全量通过**（#17–#21 为 PR #18 评审回归：并发双会话同教室/同教师、教学班新建与容量改写、行政班改绑必修、空审批决定、校区午休；覆盖方案 A 同名不同学分、培养方案幂等开班、必修座位数底线拦截、分段教室类型拦截、木桶联动与换小教室拦截、双复合外键拦截、5 道冲突安检关、单双周错峰放行、`BIT_COUNT` 学时未排齐拦截与发布、4 类调停课与冲突回滚、空教室推荐与 4 张视图校验）。

### 2. 万级排课数据 `EXPLAIN ANALYZE` 实测对比（`run_benchmark.py`）
测试规模：`course_schedule = 10,000` 行 vs 传统展开子表 `legacy_schedule_week = 140,000` 行，每项查询预热 3 次、连续实测 30 次，3 组实验优化前后返回记录集 **100% 一致**（完整执行计划见 [benchmark_result.txt](../tests/course_management/benchmark_result.txt)）：

| 对比实验 | 中位耗时 | P95 耗时 | 引擎扫描行数 | 相对提速 |
|---|---:|---:|---:|---:|
| 实验1A · 教室冲突（传统拆表 `schedule_week` + 3NF JOIN） | `0.152 ms` | `0.328 ms` | `100` | `1.0x` |
| 实验1B · 教室冲突（位图合表 + 3NF JOIN，无复合索引） | `0.142 ms` | `0.185 ms` | `100` | `1.1x` |
| **实验1C · 教室冲突（受控冗余 `term_code` + 覆盖复合索引 + 位图）** | **`0.010 ms`** | **`0.015 ms`** | **`0`** | **`16.0x`** |
| 实验2A · 教师冲突（传统拆表，违背最左前缀触发全表扫描） | `4.300 ms` | `4.330 ms` | `10000` | `1.0x` |
| **实验2B · 教师冲突（受控冗余 `term_code` + `ix_cs_teacher_lookup`）** | **`0.011 ms`** | **`0.022 ms`** | **`0`** | **`400.0x`** |
| 实验3A · 空闲教室推荐（传统拆表 + 3NF JOIN） | `6.460 ms` | `6.630 ms` | `4631` | `1.0x` |
| **实验3B · 空闲教室推荐（受控冗余 + 覆盖复合索引 + 位图）** | **`0.452 ms`** | **`0.479 ms`** | **`219`** | **`14.3x`** |

**优化分析结论**：
- **实验 2（400.0× 提速）**：复合外键 `(section_id, teacher_no)` 无法满足以 `teacher_no` 为筛选条件的**最左前缀原则**，导致 `Index scan on cs using PRIMARY` 全扫 10,000 行；建立 `ix_cs_teacher_lookup(term_code, status, teacher_no, day_of_week, start_period, end_period, week_mask)` 后直接定位范围，耗时由 `4.300 ms` 降至 `0.011 ms`。
- **实验 3（14.3× 提速）**：空闲教室推荐的内外层循环均命中 `Covering index`（`ix_classroom_type_seats` 与 `ix_cs_room_lookup`），全程免回表，扫描行数从 `4,631` 行降至 `219` 行。

---

## 七、上下游模块对接契约（总装指南）

| 协作模块 | 交互方向 | 对接表与字段约定 |
|---|---|---|
| **学籍 / 教师 / 教室 / 权限模块** | 本模块读取（外键引用） | `department(department_code)`、`major(major_code)`、`admin_class(class_no)`、`student(student_no, class_no, academic_state)`、`teacher(teacher_no, is_active)`、`classroom(room_code, seat_count, room_type, is_active)`、`user_account(account_id)` |
| **选课模块**（`sql/02-selection-*.sql`，见 [selection.md](selection.md)） | 下游读取与更新计数 | 选课外键挂载到 `teaching_section(section_id)`（v2 不再存在 v1 的 `section` 表）；公共基础表（含 `campus`、`timetable_break`、`classroom`）一律复用 `sql/00-base-schema.sql`，不得在选课脚本中重复建表；容量上限读取 `effective_capacity`；班级范围校验读取 `section_class`（空集表示全校开放）；个人选课撞课直接查 `course_schedule` 配合 `(a.week_mask & b.week_mask) <> 0` |
| **排考模块**（`sql/05-exam-schema.sql`） | 下游引用 | 考试直接引用原开课学期和课程，同一学期同一门课的多个教学班可共用一场。考生经 `enrollment.section_id` 核对教学班归属。考试类别读取 `course.assessment_type`，节次冲突读取 `course_schedule` 和 `period_time` |
| **成绩 / 评教模块** | 下游读取 | 成绩与评教锚定选课记录 `enrollment`；录分权限直接读取 `section_teacher.can_enter_score`，授课教师清单直接读 `section_teacher` 或 `course_schedule` |

---

## 八、一键复跑命令

### 1. 启动官方 MySQL 8.0 本地容器（如尚未启动）
```bash
docker run -d --name dbcd-mysql8 \
  -e MYSQL_ROOT_PASSWORD=devpass123 \
  -p 127.0.0.1:13306:3306 \
  mysql:8.0 \
  --character-set-server=utf8mb4 \
  --collation-server=utf8mb4_0900_ai_ci \
  --log-bin-trust-function-creators=1
```

### 2. 运行 21 项真实课表全流程、原生报错与评审回归验收
```bash
# 默认跑完自动清理验收库
python3 tests/course_management/run_verify.py

# 答辩演示推荐：保留验收库 course_mgmt_verify 供现场直连查询
python3 tests/course_management/run_verify.py --keep-db
```

### 3. 复跑 10,000 条仿真数据 `EXPLAIN ANALYZE` 实测
```bash
python3 tests/course_management/run_benchmark.py --rows 10000 --repeats 30 --save-report tests/course_management/benchmark_result.txt
```
