# 教务系统数据库课程设计（v2 重构主干）

北京邮电大学《数据库系统原理》课程设计（2026 年秋季，MySQL 8.0 / InnoDB / `utf8mb4`）。

本仓库已切换至 **v2 分模块重构主干**：所有模块的正式表结构、触发器、存储过程与视图统一按编号顺序部署在根目录 `sql/` 下，各模块测试脚本统一归入 `tests/<module>/`。原 v1 历史版本仍保留在 Git 提交历史中。

## 正式目录结构与模块接入编号

```text
sql/
├── 00-base-schema.sql             # 公共基础表（院系/专业/行政班/学生/教师/教室/账户）
├── 01-course-schema.sql           # [已合入基准] 课程管理 4 层 10 张核心表（培养方案/课程库/教学班/排课/调停课）
├── 02-selection-placeholder.sql   # [待选课 PR 替换] 最小 enrollment 占位表
├── 03-course-routines.sql         # [已合入基准] 课程管理原生触发器、存储过程与位图函数
├── 04-course-views.sql            # [已合入基准] 教务/教师/学生课表与 BIT_COUNT 学时对账视图
├── 05-exam-*.sql                  # 排考四表、校历、考试 API 账号与排考、选课校验
├── 06-exam-*.sql                  # 考试成绩、总评读取契约与成绩更正窗口
├── (待接入) 07-eval-*.sql         # 评教模块：锚定 enrollment，授课教师读 section_teacher/course_schedule
├── (待接入) 08-thesis-*.sql       # 毕设模块：课题表 + 学生选题表
└── seed/
    └── 01-bupt-2026-autumn.sql    # 2026 秋软工真实课表仿真数据集

tests/
└── course_management/             # 课程管理 16 项自动化验收与万级 EXPLAIN ANALYZE 压测套件

docs/
├── course-management.md           # 课程管理模块设计说明与全组契约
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
$MYSQL teaching_v2 < sql/01-course-schema.sql
$MYSQL teaching_v2 < sql/02-selection-placeholder.sql
$MYSQL teaching_v2 < sql/03-course-routines.sql
$MYSQL teaching_v2 < sql/04-course-views.sql
$MYSQL teaching_v2 < sql/seed/01-bupt-2026-autumn.sql
```

### 3. 运行自动化验收与性能压测

```bash
# 16 项真实课表业务流转与 MySQL 原生中文报错拦截验收（加 --keep-db 可保留现场演示库）
python3 tests/course_management/run_verify.py

# 10,000 条仿真排课数据 EXPLAIN ANALYZE 索引优化实测对比
python3 tests/course_management/run_benchmark.py --rows 10000 --repeats 30 --save-report tests/course_management/benchmark_result.txt
```

### 4. 接入考试后端

按后端文档列出的顺序部署考试相关的 05 和 06 脚本，或使用 `python -m backend.exam_schema exam-v2.sql` 生成用于新建库的完整脚本。[考试后端部署与接口说明](backend/README.md)

如需在加载考试扩展的数据库上回归课程管理，运行 `python tests/course_management/run_verify.py --with-exams`。

## 队友模块接入指南

1. 基于最新 `main` 拉取分支，直接复用 `sql/00-base-schema.sql` 与 `sql/01-course-schema.sql`，**不再各自维护重复上游桩表**。
2. **选课模块**：直接替换 `sql/02-selection-placeholder.sql` 为正式选课建表与例程脚本；外键关联 `teaching_section(section_id)`，容量上限读 `effective_capacity`，时间冲突查 `course_schedule` 配合 `(a.week_mask & b.week_mask) <> 0`。
3. **排考 / 成绩 / 评教 / 毕设模块**：按编号 `05`～`08` 在 `sql/` 下新增各自 DDL、例程与视图，并将测试放入 `tests/<module>/`。
4. 完整字段契约、触发器规则与实测基准见 [docs/course-management.md](docs/course-management.md)。
