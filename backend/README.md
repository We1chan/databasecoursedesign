# 教务系统后端与 v2 数据库（账号 / 毕业设计 / 考试）

按[仓库部署顺序](../README.md#2-按顺序导入全量正式数据库)建好 v2 数据库。`backend/main.py` 统一挂载账号管理、毕业设计与考试模块路由，共用 `backend/auth.py` 会话认证机制（统一使用 `user_account.password_hash`、`api_session` 与全系统 `operation_log`）。

## 一、启动与开户

```bash
python -m pip install -r backend/requirements.txt
```

如需启用毕业设计首次选题待办，在独立终端启动 Redis（关闭 RDB 和 AOF）：

```bash
redis-server --bind 127.0.0.1 --port 6380 --save '' --appendonly no
```

设置数据库连接和 Redis 地址后启动服务：

```bash
export DB_HOST=127.0.0.1 DB_PORT=13306 DB_USER=root DB_NAME=teaching_v2
read -rs DB_PASSWORD
export DB_PASSWORD
export GRADUATION_REDIS_URL=redis://127.0.0.1:6380/0
export COOKIE_SECURE=0  # 仅本机 HTTP 演示，HTTPS 使用默认值
python -m backend.auth jw_admin ADMIN
python -m backend.auth t_chen TEACHER --identity T1001
python -m uvicorn backend.main:app
```

CLI 使用现有登录名、角色和业务身份，为种子账号设置初始密码。管理员登录后可通过接口给已有学号开户。

## 二、公共登录与学生账号

下列路径统一带 `/api/v1` 前缀。登录返回会话 Cookie 和 `csrf_token`，后续写请求用 `X-CSRF-Token` 请求头提交该令牌。

| 方法与路径 | 输入或用途 |
|---|---|
| `POST /auth/login` | `login_name`、`password`，建立 8 小时会话 |
| `GET /auth/me` | 返回本人身份及角色 |
| `DELETE /auth/session` | 撤销当前会话 |
| `PATCH /auth/password` | `old_password`、`new_password`，撤销该账号全部会话并同步留痕 |
| `GET /admin/student-accounts` | 查询学生账号，可按 `student_no` 过滤，用 `limit`、`after_id` 分页 |
| `POST /admin/student-accounts` | `login_name`、`student_no`、初始 `password` |
| `PATCH /admin/student-accounts/{account_id}/state` | `state` 取 `LOCKED` 或 `ACTIVE`。锁定撤销全部会话，解锁后重新登录 |

## 三、毕业设计

| 角色 | 方法与路径 | 请求或输出 |
|---|---|---|
| 教师 | `GET /teacher/graduation/topics`、`POST /teacher/graduation/topics` | 查看本人题目，或提交 `title` 和可选的 `description` |
| 学生 | `GET /graduation/topics`、`PUT /graduation/topics/{topic_id}/nomination` | 浏览题目，提交选题意愿并取得 `request_id` |
| 出题教师 | `GET /teacher/graduation/nominations`、`PUT /teacher/graduation/topics/{topic_id}/nominations/{student_no}` | 读取本人待办，提交 `request_id` 和 `decision`（`ACCEPT` 或 `REJECT`） |
| 学生 | `GET /me/graduation`、`PATCH /me/graduation/materials` | 查本人选题，提交 `proposal`、`thesis` |
| 当前导师 | `GET /teacher/graduation/selections`、`PATCH /teacher/graduation/selections/{selection_id}/materials` | 查本人的指导名单，录入 `task_doc`、`midterm_check`、`defense_record`、`defense_score` |
| 学生 | `POST /me/graduation/changes`、`GET /me/graduation/changes` | 申请和查历史。输入 `reason`，以及 `kind: TOPIC` 和 `topic_id`，或 `kind: ADVISOR` 和 `advisor_no` |
| 相关教师 | `GET /teacher/graduation/changes`、`PUT /teacher/graduation/changes/{change_id}/decision` | 查待办，提交 `decision`（`APPROVE` 或 `REJECT`） |

材料字段保存文件地址。换题时原地址写入 `archived_materials`，换导师时沿用已有材料。评分范围为 0–100，录入后结束待审变更并关闭后续申请。

## 四、考试排考、校历与补缓考

- `exam` 以外键保存 `term_code`（原开课学期）和 `course_code`。同一学期、课程、阶段和场次性质只有一场有效考试，取消后可重排并保留原记录。多个教学班共用场次，新增或变更考生时核对其选课教学班的学期和课程。
- 在 `term.normal_teaching_ends_on` 填写正常 16 个教学周的最后一天（留空时从 `term.start_date` 起连续计算 16 周）。期末正考须落在教学结束次日 00:00 起的 14 天内。
- 教务用 `PUT /api/v1/admin/exam-follow-up-cutoffs/{term}` 为原开课学期设置更正截止时间；期末补缓考读取成绩模块 `grade` 的正考首次尝试（`REGULAR`、`attempt_no=1`）已提交总评以判定补考资格。
- 空库可用 `python -m backend.exam_schema exam-v2.sql` 生成考试模块最小建库脚本，更多说明见 [考试模块设计和测试入口](../docs/exam-module/README.md)。

## 五、合库验收

```bash
python -m pip install -r tests/requirements.txt
export GRADUATION_REDIS_URL=redis://127.0.0.1:6380/0
python -m pytest -q -s tests/integration
python -m pytest -q -s tests/test_exam_calendar_rules.py tests/test_exam_queries.py tests/test_exam_writes.py tests/test_exam_grade_integration.py
python tests/course_management/run_verify.py
python tests/selection/run_verify.py
python tests/grade_eval/run_verify.py
```
