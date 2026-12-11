# 教务系统数据库课程设计（v2 重构主干）

北京邮电大学《数据库系统原理》课程设计（2026 年秋季，MySQL 8.0 / InnoDB / `utf8mb4`）。

本仓库已切换至 **v2 分模块重构主干**：所有模块的正式表结构、触发器、存储过程与视图统一按编号顺序部署在根目录 `sql/` 下，各模块测试脚本统一归入 `tests/<module>/`。原 v1 历史版本仍保留在 Git 提交历史中。

## 正式目录结构与模块接入编号

```text
sql/
├── 00-base-schema.sql             # 公共基础表（院系/专业/行政班/学生/教师/教室/账户）
├── 00-account-schema.sql          # 账户凭据、共享会话与账号操作日志
├── 01-course-schema.sql           # [已合入基准] 课程管理 4 层 10 张核心表（培养方案/课程库/教学班/排课/调停课）
├── 02-selection-schema.sql        # 选课 5 张表（轮次/选课记录/选课日志/免听申请/重修补修申请）
├── 02-selection-routines.sql      # 选课触发器（名单、已选人数、日志一致）、存储过程与视图
├── 03-course-routines.sql         # [已合入基准] 课程管理原生触发器、存储过程与位图函数
├── 04-course-views.sql            # [已合入基准] 教务/教师/学生课表与 BIT_COUNT 学时对账视图
├── (待接入) 05-exam-*.sql         # 排考模块：外键直接挂接 teaching_section(section_id) 与 enrollment
├── (待接入) 06-grade-*.sql        # 成绩模块：锚定 enrollment，录分权读取 section_teacher.can_enter_score
├── (待接入) 07-eval-*.sql         # 评教模块：锚定 enrollment，授课教师读 section_teacher/course_schedule
├── 08-thesis-schema.sql           # 毕设题目、选题结果、换题换导师及归档
└── seed/
    └── 01-bupt-2026-autumn.sql    # 2026 秋软工真实课表仿真数据集

tests/
├── course_management/             # 课程管理 21 项自动化验收与万级 EXPLAIN ANALYZE 压测套件
├── selection/                     # 选课 17 项验收（含 20 会话并发抢课）
└── integration/                   # 账号、毕设与 v2 主干合库验收

docs/
├── course-management.md           # 课程管理模块设计说明与全组契约
├── selection.md                   # 选课模块设计说明、写入入口与对其他模块的约定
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

### 2. 按顺序导入正式数据库

```bash
MYSQL="docker exec -i -e MYSQL_PWD=devpass123 dbcd-mysql8 mysql -uroot --default-character-set=utf8mb4"
$MYSQL -e "DROP DATABASE IF EXISTS teaching_v2; CREATE DATABASE teaching_v2 CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;"
$MYSQL teaching_v2 < sql/00-base-schema.sql
$MYSQL teaching_v2 < sql/00-account-schema.sql
$MYSQL teaching_v2 < sql/01-course-schema.sql
$MYSQL teaching_v2 < sql/02-selection-schema.sql
$MYSQL teaching_v2 < sql/02-selection-routines.sql
$MYSQL teaching_v2 < sql/03-course-routines.sql
$MYSQL teaching_v2 < sql/04-course-views.sql
$MYSQL teaching_v2 < sql/08-thesis-schema.sql
$MYSQL teaching_v2 < sql/seed/01-bupt-2026-autumn.sql
```

### 3. 运行自动化验收与性能压测

```bash
# 21 项真实课表业务流转、MySQL 原生中文报错拦截与评审回归验收（加 --keep-db 可保留现场演示库）
python3 tests/course_management/run_verify.py

# 选课 17 项验收：轮次先后、必修置入不可退、时间窗、名额、冲突、并发抢课、教务调整、公选停开、免听、补修、直接写库兜底
python3 tests/selection/run_verify.py

# 10,000 条仿真排课数据 EXPLAIN ANALYZE 索引优化实测对比
python3 tests/course_management/run_benchmark.py --rows 10000 --repeats 30 --save-report tests/course_management/benchmark_result.txt
```

## 队友模块接入指南

1. 基于最新 `main` 拉取分支，直接复用 `sql/00-base-schema.sql` 与 `sql/01-course-schema.sql`，**不再各自维护重复上游桩表**。
2. **选课模块**：已接入（`sql/02-selection-*.sql`）。下游读 `enrollment(state, is_exempt, study_type)`；`teaching_section.enrolled_count` 由选课触发器维护，不要手工改。直接往 `enrollment` 批量造数据时不要在同一条语句里读 `teaching_section`（MySQL 1442），写法见 [docs/selection.md](docs/selection.md)。
3. **排考 / 成绩 / 评教模块**按编号 `05`～`07` 在 `sql/` 下接入各自 DDL、例程与视图。登录凭据和会话由 `00-account-schema.sql` 部署，调用方共用 `backend/auth.py`。各业务模块维护各自的操作日志。
4. 完整字段契约、触发器规则与实测基准见 [docs/course-management.md](docs/course-management.md)。

## 学生账号与毕设演示

已有当前 v2 数据库时，增量执行一次 `00-account-schema.sql` 和 `08-thesis-schema.sql`。账号凭据可后续设置。FastAPI、Redis 和合库验收命令见[账号与毕设后端](backend/README.md)。
