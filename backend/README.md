# 考试后端与 v2 数据库

`exam` 以外键保存 `term_code`（原开课学期）和 `course_code`。同一学期、课程、阶段和场次性质只有一场有效考试，取消后可重排并保留原记录。多个教学班可以共用这场考试，新增或变更考生时核对其选课教学班的学期和课程。退选规则由 02 选课模块执行。

## 部署

在仓库根目录安装依赖并生成空库建表脚本。

```bash
python -m pip install -r backend/requirements.txt
python -m backend.exam_schema exam-v2.sql
```

将生成的脚本导入新建的 MySQL 8.0 数据库。已有正式 v2 数据库应先具有校区、课程管理和选课结构，再依次执行 `05-exam-schema.sql`、`05-exam-auth.sql`、`05-exam-calendar.sql`、`05-exam-conflicts.sql`。节次时间来自共用的 `period_time`，考场的校区编号和名称来自 `classroom.campus_code` 和 `campus`。完整导入顺序见 [exam_schema.py](exam_schema.py)。

为服务设置 `DB_HOST`、`DB_PORT`、`DB_USER`、`DB_PASSWORD` 和 `DB_NAME`，也可用 `DB_SOCKET` 连接本机套接字。

```bash
python -m uvicorn backend.main:app
```

接口前缀为 `/api/v1`。生产环境用 HTTPS 和安全会话 Cookie。本机纯 HTTP 测试可设置 `COOKIE_SECURE=0`。应用读取 v2 `user_account` 的身份和角色。管理员可用 `python -m backend.auth` 为对应账号设置凭据，密码由终端交互输入。学生和教师须提供已存在的学号或工号。

## 校历与补缓考

在 `term.normal_teaching_ends_on` 填写正常 16 个教学周的最后一天。留空时从 `term.start_date` 起连续计算 16 周。期末正考的完整时段须落在教学结束次日 00:00 起的 14 天内。MySQL 在创建场次、编辑场次及变更校历时核对这一范围。尚未加入考生的草稿也受校历约束。

教务用 `PUT /api/v1/admin/exam-follow-up-cutoffs/{term}` 为原开课学期设置更正截止时间，提交 `closes_at`（北京时间，例如 `2027-01-31T18:00:00+08:00`）。期末补缓考的发布时刻和开考时间均须达到该截止。某学期已有期末补缓考发布后，截止时间不能延后。

期中后续场次仅安排本阶段获批缓考者。期末后续场次按人区分补考与缓考。考试模块读取成绩模块 `grade` 的正考首次尝试（`REGULAR`、`attempt_no=1`），只有截至资格判定时已提交的总评参与判定。正常且总评不合格、或已提交总评标记为缺考（`ABSENT`）的学生有补考资格。需要判定的总评缺失或尚未提交时，期末补缓考可以保存已有合格名单的草稿，发布会返回 `FINAL_COURSE_RESULTS_PENDING`。

成绩表、成绩写入和改分归成绩模块。考试侧负责等待更正截止，成绩侧需用同一截止时间限制期末正考改分，并与补考发布使用原学期的事务锁。单独部署考试时，正考与期中缓考可运行，期末补考资格需接入成绩数据。

[考试模块设计和测试入口](../docs/exam-module/README.md)
