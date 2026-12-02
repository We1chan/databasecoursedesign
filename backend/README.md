# 教务系统后端

本分支从主分支的需求分析 v0.2 和 MySQL 表结构起步，使用 Python 3.11、FastAPI 和 MySQL 8.0。第一批接口覆盖账户登录与改密（C01）、管理员发布选课轮次（K09）、学生选退课及查询结果（K10、K10a、K12）、按周查看本人课表和教师查看本班名单（K18）。学籍维护、排考、成绩和评教业务将在后续迭代接入。

## 本地启动

在工作树根目录执行：

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r backend/requirements.txt
mysql --default-character-set=utf8mb4 -u root -p
```

在 MySQL 客户端中创建空库，依次加载主分支表结构、会话及权限表、可选演示数据。下面的 `source` 路径按从仓库根目录启动客户端编写。

```sql
CREATE DATABASE teaching_dev CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE teaching_dev;
source sql/02-schema.sql
source sql/03-backend-access.sql
source sql/04-schedule-break.sql
source sql/05-campus-periods.sql
source backend/demo.sql
```

在同一客户端创建本地应用用户，将示例口令替换为自己的值。

```sql
CREATE USER 'teaching_app'@'127.0.0.1' IDENTIFIED BY '替换为本地数据库口令';
GRANT SELECT, INSERT, UPDATE, DELETE ON teaching_dev.* TO 'teaching_app'@'127.0.0.1';
```

回到 PowerShell，设置数据库连接并创建演示账号。命令逐个提示输入教务账号密码。学生及教师的 `--identity` 关联演示数据中的学号和工号。

```powershell
$env:DB_HOST = '127.0.0.1'
$env:DB_PORT = '3306'
$env:DB_NAME = 'teaching_dev'
$env:DB_USER = 'teaching_app'
$env:DB_PASSWORD = [System.Net.NetworkCredential]::new('', (Read-Host '数据库口令' -AsSecureString)).Password
$env:COOKIE_SECURE = '0'
.venv/Scripts/python -m backend.auth admin ADMIN
.venv/Scripts/python -m backend.auth student STUDENT --identity S1
.venv/Scripts/python -m backend.auth teacher TEACHER --identity T1
.venv/Scripts/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

用学生账号登录[学生工作台](http://127.0.0.1:8000/)即可查看周课表、课程详情和个人学籍，或进入选课中心办理选退课。前端由同一服务提供。

学生页面从 `frontend/index.html` 加载 `portal.js` 与样式表，通过同源的 `/api/v1` 读取本人数据。课表按学期和教学周查询，校区节次来自 `/catalog/periods`。选退课由后端校验当前轮次、名额与课表冲突，并在同一事务内更新名单、人数和操作日志。页面联调步骤及实测结果见[学生工作台与教务接口测试](../tests/README.md)。

打开 [交互接口文档](http://127.0.0.1:8000/docs) 或 [数据库连通检查](http://127.0.0.1:8000/api/v1/health)。本地 HTTP 使用上面的 `COOKIE_SECURE=0`，HTTPS 使用默认值。账号登录后会话有效期为 8 小时。数据库仅保存会话摘要。登录后的写请求携带 Cookie 及登录响应中的 `X-CSRF-Token` 值（响应字段为 `data.csrf_token`）。

## 验证一次选课

另开 PowerShell 窗口，从管理员登录开始。以下示例需要 PowerShell 7，并使用上述三个教务账号。

```powershell
$api = 'http://127.0.0.1:8000/api/v1'
function Open-CourseSession($name) {
    $jar = [Microsoft.PowerShell.Commands.WebRequestSession]::new()
    $password = [System.Net.NetworkCredential]::new('', (Read-Host "$name 密码" -AsSecureString)).Password
    $body = @{login_name=$name; password=$password} | ConvertTo-Json
    $r = Invoke-RestMethod "$api/auth/login" -Method Post -WebSession $jar -ContentType 'application/json' -Body $body
    $jar.Headers['X-CSRF-Token'] = $r.data.csrf_token
    $jar
}
$admin = Open-CourseSession admin
$round = @{
    term_code='2026-FALL'; round_name='正选'; round_kind='MAIN'; section_ids=@(1)
    starts_at=[datetimeoffset]::Now.AddMinutes(-1).ToString('o')
    ends_at=[datetimeoffset]::Now.AddDays(1).ToString('o')
} | ConvertTo-Json
$created = Invoke-RestMethod "$api/admin/selection-rounds" -Method Post -WebSession $admin -ContentType 'application/json' -Body $round
$rid = $created.data.round_id
$student = Open-CourseSession student
Invoke-RestMethod "$api/selection/rounds/$rid/sections" -WebSession $student
$enroll = "$api/selection/rounds/$rid/sections/1/enrollment"
Invoke-RestMethod $enroll -Method Put -WebSession $student -ContentType 'application/json' -Body '{"action":"SELECT"}'
Invoke-RestMethod "$api/me/timetable?term=2026-FALL&week=1" -WebSession $student
$teacher = Open-CourseSession teacher
Invoke-RestMethod "$api/teacher/sections/1/roster" -WebSession $teacher
```

再次发送相同的选课请求会返回原选课记录。将 `SELECT` 换为 `DROP` 后，教师名单和学生课表随事务提交更新。遇到名额用尽、同课程重复选、跨校区上课时间重叠或超过学分上限时，接口返回 HTTP 409，`error.code` 标明原因。轮次时间要求带时区，服务端按 UTC 校验。

## 午休与排课

已有数据库在升级后端前执行一次 `source sql/04-schedule-break.sql`。脚本在 `timetable_break` 中登记全校互斥的两个时刻（上午课结束于 12:15，下午课开始于 13:00），并用教室所在校区的实际节次时间匹配。已有排课记录保留。

管理员通过 `POST /api/v1/admin/sections/{section_id}/meetings` 新增上课安排，通过 `PUT /api/v1/admin/sections/{section_id}/meetings/{schedule_id}` 完整替换该安排的教室、节次、周次和教师。两者使用同一请求体，例如：

```json
{"room_code":"101","day_of_week":1,"first_period":4,"last_period":4,"weeks":[1,2,3],"teacher_nos":["T1"]}
```

在同一学期、星期和相交教学周内，同一教学班、行政班、实际授课教师或已选课的学生只能占用午休两侧中的一侧。学生跨班选课时也检查个人课表。违反约束返回 HTTP 409，修改失败时整笔事务回滚。不同人员可在午休两侧先后使用同一间教室。

## 数据库连接与抢课并发

所有接口共享数据库事务并发上限。每个 Uvicorn worker 默认同时处理最多 24 个数据库事务。更多请求在建立数据库连接前异步等待，提交或回滚并关闭连接后释放位置。可在启动前设置 `DB_MAX_CONCURRENT`。多 worker 部署时，将 worker 数乘以该值，并在 MySQL 的 `max_connections` 中为管理和其他服务预留连接。

在 Windows 本机使用单个 Uvicorn worker、MySQL 8.0.45 和 151 个数据库连接上限。每档运行一轮，压测脚本预先创建独立学生会话，再同时通过 HTTP 抢同一教学班。计时从客户端放行选课请求开始，包含连接建立和排队时间。

| 同时请求数 | 名额 | 修改前 503 数 | 修改后成功 / 已满 / 503 | 修改后 P95 | 修改后整批耗时 |
|---:|---:|---:|---:|---:|---:|
| 50 | 10 | 0 | 10 / 40 / 0 | 2.39 秒 | 2.45 秒 |
| 200 | 40 | 49 | 40 / 160 / 0 | 9.95 秒 | 10.06 秒 |
| 500 | 100 | 349 | 100 / 400 / 0 | 26.27 秒 | 26.74 秒 |

三档实测中，数据库已选人数、名单去重人数和成功选课日志数均等于名额。P95 表示 95% 请求在该时间内收到响应。压测复用下节的测试依赖与数据库环境变量，运行 `python -m tests.bench_selection` 可重建独立测试库并复测以上三档。

## MySQL 集成测试

测试使用 `TEST_DB_USER`、`TEST_DB_PASSWORD`、`TEST_DB_HOST` 和 `TEST_DB_PORT`。测试账号需要创建和删除测试库的权限。每个用例单独创建随机命名的 `backend_test_*` 数据库，载入正式 DDL，结束时删除该库。

```powershell
.venv/Scripts/python -m pip install -r tests/requirements.txt
$env:TEST_DB_USER = 'root'
$env:TEST_DB_PASSWORD = [System.Net.NetworkCredential]::new('', (Read-Host '测试库口令' -AsSecureString)).Password
.venv/Scripts/python -m pytest -q tests
```
