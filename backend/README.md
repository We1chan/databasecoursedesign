# 考试后端与 v2 数据库

考试 API 使用主干 v2 的公共表、课程、教学班、排课与选课接口。考试场次在同一学期内按课程、考试阶段和正考或补缓考归属。同课程的教学班共用场次，考生经选课记录关联各自的原教学班。

## 部署

在仓库根目录安装依赖并生成空库建表脚本。

    python -m pip install -r backend/requirements.txt
    python -m backend.exam_schema exam-v2.sql

将生成的脚本导入新建的 MySQL 8.0 数据库。已有 v2 课程管理数据库接入考试时，按 `backend/exam_schema.py` 列出的顺序执行 05 和 06 脚本。节次时间来自共享 period_time，测试或演示数据可用主仓库的 v2 种子或考试测试样例。设置应用使用的 DB_HOST、DB_PORT、DB_USER、DB_PASSWORD 和 DB_NAME。可使用 DB_SOCKET 连接本机套接字。

    python -m uvicorn backend.main:app

接口前缀为 /api/v1。生产使用 HTTPS 和安全会话 Cookie，本机纯 HTTP 测试可按测试脚本传入 COOKIE_SECURE=0。应用读取 v2 user_account 的身份和角色。管理员可用 python -m backend.auth 为对应的账号设置凭据，密码由终端交互输入。学生和教师须提供已存在的学号或工号。

## 考试校历与成绩更正

在 `term.normal_teaching_ends_on` 填写正常 16 个教学周的最后一日。留空时按 `term.start_date` 起连续 16 周计算。期末正考占用区间须完整落在教学结束次日 00:00 起的 14 天内。直接写入考生分配或修改期末正考时，MySQL 也校验该范围。

教务用 `PUT /api/v1/admin/exam-grade-correction-windows/{term}/{exam_period}` 配置正考更正窗口，传入北京时间 `opens_at` 和 `closes_at`。在开放时刻可以申请或批准改分，截止时刻开始可以发布期末补缓考。上游课程总评须在同一截止前确定用于补考资格的最终结果。

已部署 PR #20 版考试库时，依次执行 `05-exam-calendar.sql`、`05-exam-conflicts.sql`、`05-exam-withdrawal.sql`、`06-exam-correction-window.sql` 升级。升级完成后为需要更正和补考的原学期配置更正窗口。

## 接入与权限

- 授课老师根据原教学班的主讲关系安排学生。整门课共用考场名单和监考发布流程。
- 录分和成绩更正经考生的选课记录定位原教学班，并检查本班授课老师的 can_enter_score。代课身份无法由该字段取得考试录分权限。
- 已发布考试从结束时刻起可建单。同场共用一张成绩单。录分窗口内，任课教师通过 `POST /api/v1/teacher/exams/{exam_id}/grade-sheet/submit` 提交齐分的整场登记单，系统在同一事务发布成绩。教务通过 `GET /api/v1/admin/exams/{exam_id}/grade-sheet` 查询普通成绩单。发布后改分走单独的更正审批。
- 期中后续场次仅安排本阶段获批缓考。期末缺考且最终总评不合格时可参加补考，已发布总评中的缺考标记（`ABSENT`）按不合格认定。期末补考和缓考逐人区分。
- 学生查询仍遵循成绩发布与共享评教可见性规则。评教模块可通过 `v_exam_grade_visibility_block(student_no, term_code)` 提供成绩可见性限制。
- 考试使用 v2 教室号、楼宇和教室名。v2 的公共教室表暂无校区字段，响应中的 campus_code 和 campus_name 可为 null。

测试入口与数据库规则见 [考试模块说明](../docs/exam-module/README.md)。
