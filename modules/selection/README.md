# 模块 3｜选课模块重设计与测试说明

> 依据：[老师指导整理-20261208.md](../../docs/老师指导整理-20261208.md)、[模块指导/03-选课.md](../../docs/模块指导/03-选课.md)、[模块指导/09-审核与申请.md](../../docs/模块指导/09-审核与申请.md)
> 适用数据库：MySQL 8.0.16+（InnoDB，`utf8mb4`，UTC 时间，`READ COMMITTED`）

---

## 1. 相对旧版 `sql/02-schema.sql` 的改造清单

本次按老师 12 月 8 日的指导意见，将选课模块从原 63 表大库中独立重构，重点解决**拆表冗余、选课挂载路径、大审核表空字段、教室容量联动限额、数据库层可测约束**五个问题：

| 改动项 | 旧版设计（`sql/02-schema.sql`） | 新版设计（本模块） | 对应老师意见 |
|---|---|---|---|
| **选课挂载关系** | `enrollment` 外键强绑定 `(round_id, section_id) → round_section`，必修课不走轮次无法直接落库 | `enrollment` 直接外键到 `section(section_id)`；`round_id` 允许为 `NULL`（`AUTO_REQUIRED` 自动置入时为空） | 选课挂 `section`（教学班），不挂排课，也不强绑中间表（B `02:56`、`06:03`） |
| **精简选课轮次（方案 A）** | 拆成 3 张表：`selection_round` + `round_class` + `round_section` | **只保留 `selection_round` 1 张表**，砍掉 `round_class`（行政班范围由 `section_class` 管）和 `round_section`（开课范围由 `section.term_code` 与 `state='OPEN'` 管） | 无谓拆表又冗余效率又低；保留轮次负责正选/退补选时间窗与学分上限（A `02:17`、`21:30`） |
| **选课记录与过程日志** | `enrollment` + `enroll_log` 分开 | **保留两张表**，`enroll_log` 补充 `AUTO_ENROLL`、`CANCEL_SECTION` 动作类型 | 老师认可结果表与过程日志职责不同（A `02:39`） |
| **拆分审核申请大表** | `request` + `approval_log` + `exempt_req` + `retake_req` | 脱离通用 `request` 大表，拆回本模块为两张独立业务申请表：**`exempt_application`**（直接关联 `enrollment_id`）和 **`retake_application`**（直接关联 `student_no`、`course_code`、`term_code`） | 不同申请字段差异大，不能塞在一张大表里制造大量空字段，必须关联回对应业务表（A `14:43`–`16:34`） |
| **名额约束升级（加分项）** | 只判断静态 `section.capacity` | 新增视图 `v_section_effective_capacity`，**联动排课所用教室座位数反推有效容量**：`LEAST(section.capacity, MIN(classroom.seat_count))`；未排教室时平滑回退到 `section.capacity` | 关联教室人数约束选课上限（B `11:26`、“那肯定打得很高啊”） |
| **必修课自动置入与禁退** | 未在数据库层区分自动置入与学生自选 | `enrollment` 增加 `enroll_source`（`AUTO_REQUIRED` / `STUDENT_SELECT` / `ADMIN_ADJUST`），提供 `sp_auto_enroll_required` 自动置入，并在触发器与存储过程双层拦截学生退选必修课 | 必修课按行政班自动置入且不可退（B `03:06`、`03-选课.md`） |
| **数据库层真实拦截** | 业务校验主要写在 Python 脚本中 | 用 **CHECK + 虚拟列唯一键 + 触发器 + 存储过程** 在 MySQL 内直接拦截并抛出清晰中文错误提示（`SQLSTATE '45000'`） | 必须让老师看到数据库的真实报错反应（A `21:14`、B `14:38`–`15:08`） |

---

## 2. 本模块 5 张核心表与 E-R 关系

```mermaid
erDiagram
    term ||--o{ selection_round : "包含轮次"
    student ||--o{ retake_application : "提交重修/补修申请"
    course ||--o{ retake_application : "申请重修课程"
    term ||--o{ retake_application : "重修学期"

    student ||--o{ enrollment : "选课"
    section ||--o{ enrollment : "被选(教学班)"
    selection_round |o--o{ enrollment : "经由轮次(必修置入可空)"
    retake_application |o--o{ enrollment : "凭审批资格选课"

    enrollment ||--o{ enroll_log : "记录选退过程"
    selection_round |o--o{ enroll_log : "操作轮次"
    enrollment ||--o{ exempt_application : "提交免听申请"
```

| 序号 | 表名 | 职责 | 主键 / 关键约束 |
|---|---|---|---|
| 1 | `selection_round` | 正选 / 退补选轮次（时间窗、学分上限、状态） | PK `round_id`；UQ `(term_code, round_name)`；CHECK `ends_at > starts_at` |
| 2 | `retake_application` | 重修 / 补修独立申请表（含缴费流水与审批字段） | PK `application_id`；虚拟列唯一键防同学生同课同学期重复待审/已过；UQ `payment_ref`；CHECK 审批与缴费状态一致性 |
| 3 | `enrollment` | 学生选课结果表（下游成绩、评教直接挂接点） | PK `enrollment_id`；UQ `(student_no, section_id)`；FK 直连 `section`、`student`、`selection_round`、`retake_application` |
| 4 | `enroll_log` | 选课、退选、自动置入、停开、教务调整过程日志 | PK `log_id`；FK `enrollment_id`、`round_id`、`actor_id` |
| 5 | `exempt_application` | 免听独立申请表（审批通过同事务写 `enrollment.is_exempt=1`） | PK `application_id`；FK `enrollment_id`；虚拟列唯一键防同一选课重复待审；CHECK 审批字段一致性 |

---

## 3. 与其他模块的接口约定（当前沿用 `sql/02-schema.sql` 命名）

### 上游依赖（由其他模块提供，本目录用 `01-upstream-stubs.sql` 做独立测试桩）
- **学生与账户（学籍/公共）**：`student(student_no, class_no, academic_state)`、`admin_class(class_no, major_code, entry_year)`、`user_account(account_id, student_no, teacher_no)`
- **培养方案与课程（模块 1）**：`term(term_code, week_count)`、`course(course_code, course_name)`、`program(program_id, major_code, entry_year)`、`program_course(program_id, course_code, course_attribute)`
- **排课与教学班（模块 2）**：
  - `section(section_id, course_code, term_code, offering_kind, min_enrollment, capacity, enrolled_count, state)`
  - `section_class(section_id, class_no)`（精细教学班与行政班映射；空集合表示面向全校的公选课）
  - `section_teacher(section_id, teacher_no, duty)`
  - `schedule` + `schedule_week` + `classroom(room_code, campus_code, seat_count, is_active)` + `period_time` + `timetable_break`
  - **解耦设计**：所有排课时间与午休冲突查询均收口在视图 `v_selection_schedule_slot` 中。后续模块 2 如果把 `schedule_week` 合并进 `schedule(week_start, week_end)`，**只需修改这 1 个视图定义**，选课表、触发器和存储过程无需改动。

### 下游输出（供成绩模块、评教模块直接关联）
- `enrollment(enrollment_id)`：PK 与 `(student_no, section_id)` 唯一键保持与原设计一致，成绩与评教模块可直接外键引用 `enrollment_id`。
- 读模型视图：`v_section_effective_capacity`（含教室容量反推上限）、`v_student_selection_overview`、`v_student_weekly_timetable`、`v_teacher_section_roster`。

---

## 4. 文件清单与运行方式

| 文件 | 说明 |
|---|---|
| [01-upstream-stubs.sql](01-upstream-stubs.sql) | 独立运行所需的上游最小表结构（沿用 `02-schema.sql` 命名；全组联调时可替换为各模块正式 DDL） |
| [02-selection-schema.sql](02-selection-schema.sql) | 新版选课模块 5 张核心表 DDL |
| [03-selection-routines.sql](03-selection-routines.sql) | 5 个视图、2 个兜底触发器、10 个事务存储过程（含中文报错提示与统一锁序） |
| [04-seed.sql](04-seed.sql) | 覆盖必修、限班选修、公选、跨校区、午休冲突、小教室容量反推、免听、重修的完整演示数据 |
| [05-demo-tests.sql](05-demo-tests.sql) | 纯 MySQL 16 项自动化自测脚本（直接在 Workbench / CLI 输出 PASS 汇总表）+ 现场红字报错演示语句 |
| [test_selection_module.py](test_selection_module.py) | Python 自动化集成测试（含 20 线程并发抢最后 1 个名额不超卖验证） |

### 方式一：MySQL CLI 或 MySQL Workbench 直接跑（推荐答辩现场展示）

```sql
CREATE DATABASE selection_demo CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE selection_demo;
SOURCE modules/selection/01-upstream-stubs.sql
SOURCE modules/selection/02-selection-schema.sql
SOURCE modules/selection/03-selection-routines.sql
SOURCE modules/selection/04-seed.sql
SOURCE modules/selection/05-demo-tests.sql
```

在 MySQL Workbench 中按顺序打开并执行 `01`～`05` 后，`05-demo-tests.sql` 会直接输出 16 项业务与边界测试的 `PASS` 表格以及 MySQL 捕获到的中文报错文本；文末还附有**单条可执行演示 SQL**，可直接现场点执行给老师看“已满后再加人 → 触发 MySQL 1644 中文报错”。

### 方式二：Python 自动化测试（含 20 并发抢课压测）

```powershell
$env:DB_TEST_HOST = '127.0.0.1'
$env:DB_TEST_PORT = '3306'
$env:DB_TEST_USER = 'root'
$env:DB_TEST_PASSWORD = '你的密码'
python -m unittest modules/selection/test_selection_module.py -v
```
