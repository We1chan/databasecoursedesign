# 教务系统数据库课程设计

北京邮电大学《数据库系统原理》课程设计（2026 年秋季）。

课程只要求完成**与数据库相关的**需求分析、结构设计、业务测试与优化，不要求实现完整系统。本仓库的交付物是：需求与设计文档、MySQL 建表与迁移脚本、可复现的测试数据与测试脚本、业务测试与优化报告；`backend/` 下的 FastAPI 演示服务仅用于联调验证接口与事务行为。

## 1. 项目范围与规模

- **负责的子系统**：学生信息管理、课程与选课管理、考试管理、成绩管理、评教管理（用例编号 S / K / E / G / P）。
- **不做的子系统**：毕设管理、教室管理、教师信息管理；教室、教师以镜像表只读引用。
- **数据库**：MySQL 8.0.16+（实测 8.0.45），InnoDB，`utf8mb4`，严格 SQL 模式；应用事务使用 `READ COMMITTED`。
- **初始化后的结构**：65 张基表、4 个视图、105 个外键、64 个 CHECK 约束、1 个触发器（统计口径见[设计说明书 §6.1](<docs/02-系统设计说明书.md>)）。
- **验证规模**：19 项数据库回归覆盖需求中 30 个「核心」用例；33 项课程业务用例；120,000 条申请下的索引实验；500 人规模选课验证与 500 并发抢课压测。

## 2. 快速开始（macOS / Linux）

### 2.1 建库与导入演示环境

```bash
# 1) 创建空库（字符集必须是 utf8mb4；脚本会 SET NAMES utf8mb4）
mysql -u root -p -e "CREATE DATABASE teaching_dev \
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;"

# 2) 按顺序执行结构脚本（顺序依据设计说明书 §6.3）
cd 数据库课程设计
mysql -u root -p teaching_dev < sql/02-schema.sql
mysql -u root -p teaching_dev < sql/03-backend-access.sql
mysql -u root -p teaching_dev < sql/04-schedule-break.sql
mysql -u root -p teaching_dev < sql/05-campus-periods.sql
mysql -u root -p teaching_dev < sql/06-request-queue-index.sql
mysql -u root -p teaching_dev < sql/09-campus-lunch-break.sql

# 3) 可选：演示数据（给后端 demo 用）
mysql -u root -p teaching_dev < backend/demo.sql
```

> `07-seed-data.sql`（约 1.2 万行样例数据）与 `08-business-tests.sql`（33 项业务演示）是**独立的样例/验收链**，在另一空库按 `02→03→04→05→07→08` 导入即可，不要和 `backend/demo.sql` 混在同一库重复导入。

### 2.2 启动演示后端（可选）

```bash
python3 -m venv .venv && source .venv/bin/activate
python3 -m pip install -r backend/requirements.txt

export DB_HOST=127.0.0.1 DB_PORT=3306 DB_NAME=teaching_dev \
       DB_USER=teaching_app DB_PASSWORD='你的数据库口令' COOKIE_SECURE=0
# 先在 MySQL 中为应用建账号：
#   CREATE USER 'teaching_app'@'127.0.0.1' IDENTIFIED BY '...';
#   GRANT SELECT, INSERT, UPDATE, DELETE ON teaching_dev.* TO 'teaching_app'@'127.0.0.1';

python3 -m backend.auth admin ADMIN
python3 -m backend.auth student STUDENT --identity S1
python3 -m backend.auth teacher TEACHER --identity T1
python3 -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

打开 <http://127.0.0.1:8000/docs> 查看交互接口文档，<http://127.0.0.1:8000/api/v1/health> 检查数据库连通。

### 2.3 跑测试

```bash
python3 -m pip install -r tests/requirements.txt

# 数据库回归（19 项，每个用例自建临时库，用完即删）
export DB_TEST_HOST=127.0.0.1 DB_TEST_PORT=3306 DB_TEST_USER=course_test
read -rs DB_TEST_PASSWORD; export DB_TEST_PASSWORD
python3 -B -m unittest discover -s tests -p test_workflows.py -v

# 索引优化实验（12 万条申请，打印优化前后耗时）
python3 -B tests/benchmark.py --rows 120000 --repeats 30

# 演示后端接口测试（pytest，环境变量 TEST_DB_* 或 DB_TEST_*）
python3 -m pytest -q tests/test_backend.py
```

500 人规模验证脚本 `tests/mysql_validation/verify.py --scale` 会自建临时 MySQL 实例，按 [tests/mysql_validation/README.md](<tests/mysql_validation/README.md>) 在 Windows 环境实测（需要 `mysqld`/`mysql` 在 PATH）。

## 3. 仓库结构

```
├── 01-课程基本信息.png 等      # 课程要求、评分标准与提交材料
├── README.md                   # 本文件
├── docs/
│   ├── 需求分析文档.md          # v0.2 主需求（含 11/17 检查点结论）
│   ├── 01-学生端业务调研与需求分析.md  # 北邮教务系统学生端实测记录
│   ├── 02-系统设计说明书.md     # 功能/事务/逻辑/物理结构与验证
│   ├── 03-数据库测试与优化报告.md  # 19 项回归、索引实验、规模验证
│   ├── diagrams/               # E-R、用例、物理主干图（gen_*.mjs 可重新生成）
│   └── evidence/               # 回归与索引实验原始输出
├── sql/                        # 结构、迁移、样例数据与业务演示脚本
├── backend/                    # FastAPI 演示服务（16 个接口）
├── tests/                      # 数据库回归、业务用例、压测与规模验证
└── scripts/seed_data.py        # 确定性样例数据生成器
```

## 4. 文档与课程提交材料对照

| 课程要求 | 对应材料 |
|---|---|
| 需求分析（功能需求、概念结构） | [需求分析文档](<docs/需求分析文档.md>)、[学生端调研](<docs/01-学生端业务调研与需求分析.md>) |
| 系统设计（功能模块、核心流程、逻辑结构、物理结构） | [系统设计说明书](<docs/02-系统设计说明书.md>) |
| 测试文档（方案、发现的问题、优化方案） | [数据库测试与优化报告](<docs/03-数据库测试与优化报告.md>)、[回归输出](<docs/evidence/stage3-workflows.txt>)、[索引实验输出](<docs/evidence/stage3-benchmark.txt>) |
| 测试脚本与测试数据 | [tests/](tests/test_workflows.py)、[fixtures.py](tests/fixtures.py)、[seed_data.py](scripts/seed_data.py)、[07-seed-data.sql](sql/07-seed-data.sql) |
| 核心业务测试 | [test_workflows.py](tests/test_workflows.py)（19 项回归）、[test_business_cases.py](tests/test_business_cases.py)（33 项课程业务）、[08-business-tests.sql](sql/08-business-tests.sql) |
| 数据库优化方案 | [报告 §5](<docs/03-数据库测试与优化报告.md>)、[06-request-queue-index.sql](sql/06-request-queue-index.sql) |

## 5. SQL 脚本与数据库机制

### 5.1 脚本顺序

**演示环境链**（`backend/demo.sql` 前）：`02` → `03` → `04` → `05` → `06` → `09`。
**样例与业务演示链**（独立空库）：`02` → `03` → `04` → `05` → `07` → `08`。

| 脚本 | 内容 |
|---|---|
| [02-schema.sql](sql/02-schema.sql) | 63 张基表、3 个视图、全部主外键与 CHECK 约束（核心 DDL） |
| [03-backend-access.sql](sql/03-backend-access.sql) | 登录会话表 `api_session`、三个角色与默认授权 |
| [04-schedule-break.sql](sql/04-schedule-break.sql) | 初版午休配置、`v_schedule_slot` 排课时段视图、排课授权 |
| [05-campus-periods.sql](sql/05-campus-periods.sql) | 三校区及各自的节次时间（可重复执行，`ON DUPLICATE KEY UPDATE`） |
| [06-request-queue-index.sql](sql/06-request-queue-index.sql) | 待办队列索引优化迁移（一次性执行） |
| [07-seed-data.sql](sql/07-seed-data.sql) | 固定随机种子的虚构样例数据（由 `scripts/seed_data.py --dump-sql` 生成） |
| [08-business-tests.sql](sql/08-business-tests.sql) | 33 项课程核心业务的查询/写入演示（含回滚事务） |
| [09-campus-lunch-break.sql](sql/09-campus-lunch-break.sql) | 午休规则按校区迁移；新增校区由触发器补默认值 |

### 5.2 机制在哪里：约束、视图、事务、权限

这个项目的设计原则是「**静态完整性交给 DDL，跨行跨表业务规则交给事务层，查询范围交给视图与授权**」，不是靠触发器堆砌：

- **静态完整性（DDL）**：65 张表全部有主键；105 个外键；33 个唯一约束；64 个 CHECK（范围、容量、起止顺序、成绩区间、多媒体教室匹配等）。设计说明 §5.3 按「校验位置」逐条列出。
- **视图（4 个）**：`v_student_grade`（已发布且该学期评教完成才可见）、`v_teacher_roster`（本人授课名单，含免听标记）、`v_teacher_eval_result`（已汇总的评教结果）、`v_schedule_slot`（排课按周展开的真实时段）。
- **事务层（跨行规则）**：选课名额、学分上限、时间/午休冲突、成绩比例合计、评教资格等跨行规则，在写入事务里按统一锁序检查（设计说明 §5.3），由 [tests/](tests/test_workflows.py) 的 19 项回归和 `backend/` 的事务代码实现与验证。
- **权限**：`user_account / role / permission / user_role / role_permission` 五张 RBAC 表 + 8 小时会话表 + CSRF；学生、教师的查询范围由会话身份约束。
- **索引**：27 个命名业务索引（外加 PK/UQ），设计说明 §5.2 按访问场景列出依据；`06` 是针对「不限类型待办」的物理查询优化。
- **触发器/存储过程**：全仓库只有 `09` 的 1 个维护型触发器 `campus_default_lunch`（新增校区时自动写入默认午休时刻）。**没有**存储过程、函数、事件：课程必做只要求测试数据「存储过程注入或写代码均可」，本项目用 `scripts/seed_data.py` 与 `tests/fixtures.py` 以代码注入；跨行业务规则放在事务层，便于测试和返回明确错误码。
- **一次性脚本提醒**：`03`、`04`、`06`、`09` 含建表/改名/加索引，只能执行一次；`05` 可重复执行。升级已部署的演示库时，先执行 `09` 再启动新版后端。

### 5.3 测试数据可复现

`sql/07-seed-data.sql` 不是手写数据，而是生成物，可原样重建：

```bash
python3 scripts/seed_data.py --dump-sql sql/07-seed-data.sql
```

生成器固定随机种子 `20261207`，默认规模倍数 1（`--scale` 可放大），输出与仓库中的 `07` 逐字节一致。

## 6. 当前状态

- 主分支 `main` 为最新整合版本，所有课程材料均已合入。
- 历史分支 `stage3/db-test` 的内容已通过 PR #6 合入 main，保留仅作记录。
- 分支 `feat/student-portal`（学生工作台页面 + 后端小改动 + 联调说明）与 main 无文本冲突，正在评审（见 Pull Requests）。
- 课程节点：12/08 数据库优化方案实施与业务测试（开放预约验收）；12/15 课程文档提交截止；12/22 终期验收汇报。

## 7. 贡献者

[We1chan](https://github.com/We1chan)、[korwave](https://github.com/korwave)、[hsqwq](https://github.com/hsqwq)、[bladebc](https://github.com/bladebc)。
提交历史见 `git log`，各阶段贡献与合并记录见 Pull Requests #1–#11。
