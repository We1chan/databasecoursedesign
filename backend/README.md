# 学生账号与毕业设计 API

按[仓库部署顺序](../README.md#2-按顺序导入正式数据库)建好 v2 数据库。已有 v2 库可增量执行一次 `00-account-schema.sql` 和 `08-thesis-schema.sql`。`user_account` 的既有主键、角色和业务关联继续有效。没有密码的账号可用于数据库业务归因，设置初始密码后才可登录。

## 启动与开户

```bash
python -m pip install -r backend/requirements.txt
```

在独立终端启动用于首次选题待办的 Redis，关闭 RDB 和 AOF。重启 Redis 后，尚未确认的选题可以重新提交。

```bash
redis-server --bind 127.0.0.1 --port 6380 --save '' --appendonly no
```

设置数据库连接和 Redis 地址。下面用根目录 README 的本地演示库举例，数据库口令从终端读入。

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

CLI 使用现有登录名、角色和业务身份，为种子账号设置初始密码。管理员登录后可通过接口给已有学号开户。每个账号一个角色，教师兼任教务时单独使用教务账号。

## 公共登录与学生账号

下列路径统一带 `/api/v1` 前缀。登录返回会话 Cookie 和 `csrf_token`，后续写请求用 `X-CSRF-Token` 请求头提交该令牌。

| 方法与路径 | 输入或用途 |
|---|---|
| `POST /auth/login` | `login_name`、`password`，建立 8 小时会话 |
| `GET /auth/me` | 返回本人身份及角色 |
| `DELETE /auth/session` | 撤销当前会话 |
| `PATCH /auth/password` | `old_password`、`new_password`，撤销该账号全部会话 |
| `GET /admin/student-accounts` | 查询学生账号，可按 `student_no` 过滤，用 `limit`、`after_id` 分页 |
| `POST /admin/student-accounts` | `login_name`、`student_no`、初始 `password` |
| `PATCH /admin/student-accounts/{account_id}/state` | `state` 取 `LOCKED` 或 `ACTIVE`。锁定撤销全部会话，解锁后重新登录 |

师生模块共用 `backend/auth.py` 提供的登录、会话和身份检查。开户、锁定、解锁或改密成功时，账号模块在同一事务写入 `account_operation_log`，保存操作者、目标账号、动作和时间。

## 毕业设计

| 角色 | 方法与路径 | 请求或输出 |
|---|---|---|
| 教师 | `GET /teacher/graduation/topics`、`POST /teacher/graduation/topics` | 查看本人题目，或提交 `title` 和可选的 `description` |
| 学生 | `GET /graduation/topics`、`PUT /graduation/topics/{topic_id}/nomination` | 浏览题目，提交选题意愿并取得 `request_id` |
| 出题教师 | `GET /teacher/graduation/nominations`、`PUT /teacher/graduation/topics/{topic_id}/nominations/{student_no}` | 读取本人待办，提交 `request_id` 和 `decision`（`ACCEPT` 或 `REJECT`） |
| 学生 | `GET /me/graduation`、`PATCH /me/graduation/materials` | 查本人选题，提交 `proposal`、`thesis` |
| 当前导师 | `GET /teacher/graduation/selections`、`PATCH /teacher/graduation/selections/{selection_id}/materials` | 查本人的指导名单，录入 `task_doc`、`midterm_check`、`defense_record`、`defense_score` |
| 学生 | `POST /me/graduation/changes`、`GET /me/graduation/changes` | 申请和查历史。输入 `reason`，以及 `kind: TOPIC` 和 `topic_id`，或 `kind: ADVISOR` 和 `advisor_no` |
| 相关教师 | `GET /teacher/graduation/changes`、`PUT /teacher/graduation/changes/{change_id}/decision` | 查待办，提交 `decision`（`APPROVE` 或 `REJECT`） |

材料字段保存文件地址。换题时原地址写入 `archived_materials`，换导师时沿用已有材料。变更历史包含双方各自的工号、决定和投票时间。评分范围为 0–100，录入后结束待审变更并关闭后续申请。

## 合库验收

自动化验收为每个用例创建和清理独立数据库。使用根目录说明中的 MySQL 容器和独立 Redis，或者通过 `DB_TEST_CONTAINER`、`DB_TEST_HOST`、`DB_TEST_PORT`、`DB_TEST_USER` 和 `DB_TEST_PASSWORD` 指定测试环境。直连时将 `DB_TEST_CONTAINER` 设为空并在 PATH 提供 `mysql` 客户端。

```bash
python -m pip install -r tests/requirements.txt
export GRADUATION_REDIS_URL=redis://127.0.0.1:6380/0
python -m pytest -q -s tests/integration
python tests/course_management/run_verify.py
python tests/selection/run_verify.py
```

三套测试都加载 v2 正式脚本，专项覆盖同一账号在选课和毕设中的角色与状态判断、跨账号访问、会话撤销、双选并发、材料与变更。课程和选课回归使用相同的部署顺序。
