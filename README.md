# 教务系统数据库课程设计（v2 全模块整合主干）

北京邮电大学《数据库系统原理》课程设计（2026 年秋季，MySQL 8.0 / InnoDB / `utf8mb4`）。

本仓库已完成 **v2 全模块整合**：所有模块的正式表结构、触发器、存储过程与视图统一按编号顺序部署在根目录 `sql/` 下，各模块测试与压测脚本统一归入 `tests/`。原 v1 历史版本仍保留在 Git 提交历史中。

**正式文档以 `submit/` 下的三份 Word 为准**：`01-需求分析文档.docx`、`02-系统设计文档.docx`、`03-数据库测试与优化报告.docx`。`docs/` 下的需求、设计、测试与各模块说明 md 已作废，只作历史留档。

## 正式目录结构与模块接入编号

```text
sql/
├── 00-base-schema.sql             # 公共基础表（院系/专业/行政班/学生/教师/校区/午休/教室/账户）
├── 00-account-schema.sql          # 账户凭据（user_account.password_hash）、共享会话与统一操作日志（operation_log）
├── 01-course-schema.sql           # 课程管理 4 层 10 张核心表（培养方案/课程库/教学班/排课/调停课）
├── 02-selection-schema.sql        # 选课 5 张表（轮次/选课记录/选课日志/免听申请/重修补修申请）
├── 02-selection-routines.sql      # 选课触发器（名单、已选人数、日志一致）、存储过程与视图
├── 03-course-routines.sql         # 课程管理原生触发器、存储过程与位图函数
├── 04-course-views.sql            # 教务/教师/学生课表与 BIT_COUNT 学时对账视图
├── 05-exam-*.sql                  # 排考四表、校历、考试 API 认证/日志与排考冲突校验
├── 06-grade-*.sql                 # 成绩管理 4 表（成绩/查卷复核/更正申请/追责日志）、北邮 GPA 与防篡改
├── 07-eval-*.sql                  # 评教管理 2 表（批次/评教）、五道安检与先评教后查分视图
├── 08-thesis-schema.sql           # 毕设题目、选题结果、换题换导师及归档
└── seed/
    ├── 01-bupt-2026-autumn.sql    # 2026 秋软工真实课表仿真数据集
    └── 02-grade-eval-seed.sql     # 成绩与评教全场景仿真数据集

tests/
├── course_management/             # 课程管理 21 项自动化验收与万级 EXPLAIN ANALYZE 压测套件
├── selection/                     # 选课 17 项验收（含 20 会话并发抢课）
├── exam_module/                   # 考试 HTTP 验收、测试数据与历史快照脚本
├── grade_eval/                    # 成绩与评教 25 项验收与万级 EXPLAIN ANALYZE 压测套件
└── integration/                   # 账号、毕设与 v2 全库合库验收

submit/                            # 正式提交材料：三份 Word 文档、配图、建库与测试脚本副本

docs/
├── course-management.md           # （已作废，仅留档）课程管理模块设计说明与全组契约
├── selection.md                   # （已作废，仅留档）选课模块设计说明、写入入口与对其他模块的约定
├── exam-module/                   # （说明已作废，仅留档）考试模块设计说明与实测留档
├── grade-eval.md                  # （已作废，仅留档）成绩与评教模块重构设计说明与压测报告
├── 模块指导/                      # 12 月 8 日课堂审阅分模块整理
└── 课程材料/                      # 课程基本信息、必做内容与评分标准
```

## 快速部署（官方 MySQL 8.0）

### 1. 启动本地 MySQL 8.0 容器（或使用本机 MySQL 8.0.16+）

```bash
docker run -d --name dbcd-mysql8 \
  -e MYSQL_ROOT_PASSWORD=devpass123 \
  -p 127.0.0.1:13306:3306 \
  mysql:8.0 \
  --character-set-server=utf8mb4 \
  --collation-server=utf8mb4_0900_ai_ci \
  --log-bin-trust-function-creators=1
```

### 2. 按顺序导入全量正式数据库

```bash
MYSQL="docker exec -i -e MYSQL_PWD=devpass123 dbcd-mysql8 mysql -uroot --default-character-set=utf8mb4"
$MYSQL -e "DROP DATABASE IF EXISTS teaching_v2; CREATE DATABASE teaching_v2 CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;"
for f in \
  sql/00-base-schema.sql \
  sql/00-account-schema.sql \
  sql/01-course-schema.sql \
  sql/02-selection-schema.sql \
  sql/02-selection-routines.sql \
  sql/03-course-routines.sql \
  sql/04-course-views.sql \
  sql/05-exam-schema.sql \
  sql/05-exam-auth.sql \
  sql/05-exam-calendar.sql \
  sql/05-exam-conflicts.sql \
  sql/06-grade-schema.sql \
  sql/06-grade-routines.sql \
  sql/06-grade-views.sql \
  sql/07-eval-schema.sql \
  sql/07-eval-routines.sql \
  sql/07-eval-views.sql \
  sql/08-thesis-schema.sql \
  sql/seed/01-bupt-2026-autumn.sql \
  sql/seed/02-grade-eval-seed.sql; do
  $MYSQL teaching_v2 < "$f"
done
```

### 3. 运行各模块自动化验收与性能压测

```bash
# 课程管理 21 项验收（在全量 00~08 库上运行）
python3 tests/course_management/run_verify.py

# 选课 17 项验收（含 20 会话并发抢课）
python3 tests/selection/run_verify.py

# 成绩与评教 25 项验收
python3 tests/grade_eval/run_verify.py

# 考试模块（含与成绩模块联调）与账号/毕设 pytest 验收
python3 -m pytest -q tests/test_exam_calendar_rules.py tests/test_exam_queries.py tests/test_exam_writes.py tests/test_exam_grade_integration.py
python3 -m pytest -q tests/integration

# 万级规模 EXPLAIN ANALYZE 压测
python3 tests/course_management/run_benchmark.py --rows 10000 --repeats 30 --save-report tests/course_management/benchmark_result.txt
python3 tests/grade_eval/run_benchmark.py --rounds 20 --save-report tests/grade_eval/benchmark_result.txt
```

### 4. 后端服务说明

统一的 FastAPI 后端同时挂载账号管理、毕业设计与考试排考路由，详参见 [后端部署与接口说明](backend/README.md)。
