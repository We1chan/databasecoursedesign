# 考试模块设计、数据库与测试

> **本文件已作废（2026-12-14）**：正式文档以 `submit/` 下的三份 Word 为准（`01-需求分析文档.docx`、`02-系统设计文档.docx`、`03-数据库测试与优化报告.docx`）。本文件只作历史留档，内容不再同步，与 Word 不一致时以 Word 为准。

正式建库使用主干 v2 的课程和选课表，再加载 05 考试脚本。使用共用的学期、教室、校区和节次数据。部署顺序与运行配置见 [考试后端](../../backend/README.md)。

## 数据模型和去重依据

[考试与排考指导](../模块指导/04-考试与排考.md)要求说明数据的来源和去重依据。排课先确定当期开课的课程、老师、学分、考核方式和容量。正式选课表记录学生与教学班的关系。考试场次直接保存原开课学期和课程。考生通过选课编号关联学生与原教学班，写入时校验教学班归属。

| 表 | 一条记录的含义 | 主键和依赖 |
| --- | --- | --- |
| `exam` | 一场正考或补缓考的原开课学期、课程、阶段、起止和发布状态 | 主键 `exam_id`。外键 `term_code`、`course_code`。学期、课程、阶段和场次性质唯一定位未取消的场次，包含空草稿 |
| `exam_candidate` | 一条选课结果在一场考试中的考场分配 | 主键 `(exam_id, enrollment_id)`，分别引用考试、选课和教室。选课对应教学班的学期、课程须与场次相同 |
| `invigilation` | 一名教师在一场考试中的监考教室 | 主键 `(exam_id, teacher_no)`，引用考试、教师和教室 |
| `deferral_req` | 一条选课结果针对一个考试阶段的缓考申请与审核 | 主键 `(enrollment_id, exam_period)`，引用选课和审核账户 |

考试时间只在 `exam` 保存一次。考场清单、人数和学号由考生分配与选课结果查询，考试容量直接读教室基础表。一场考试使用多个考场时共享场次时间，改期只更新这一处。监考教师实际负责的教室需要单独记录，同一考场可以安排多名监考。考试安排由考试编号和选课编号定位。补考和缓考的个人类别从资格和审批结果推导，场次只保存正考或补缓考的性质。

## 业务规则与事务边界

1. **场次与名单。** 正考从正式选课读有效名单，退选时间和必修退选由选课模块管理。首位授课老师在锁定校历后一次保存场次归属、统一时间与本人教学班的首批考生，同学期同课程的其他老师沿用场次。任一写入失败即整笔回滚。数据库保留已取消的场次，并拒绝把已有考生的教学班改到其他学期或课程。齐备应考名单后才可发布，同一学号同场只安排一次。
2. **时间与资源。** 期末正考完整落在正常 16 个教学周结束后的两个星期，以实际教学结束日为准。排考与调课双向检查普通课的教室、考生与监考教师冲突。选课时也检查学生是否与尚未取消的排考发生冲突。采用半开区间，结束时刻可以与另一占用的开始时刻相同。
3. **考场与监考。** 可分多个房间，也可由不同教学班共用同一房间。排考写入时锁定资源并复核容量。一名监考教师同场负责一间教室，发布时每间考场至少有一名监考。
4. **缓考申请。** 每条选课记录每阶段限一次。理由最多 500 字，证明引用最多 250 字，均须含非空白字符。申请和审核须在正考开考前。改期或取消重排复用同阶段已保存的审核记录。
5. **补缓考资格。** 期中后续场次仅接收本阶段获批缓考者。期末区分获批缓考者和符合资格的补考者。补考读取已提交的正考总评，正常且不合格或总评标记缺考者有资格。待提交结果阻止期末补缓考发布。发布须达到原开课学期的期末正考更正截止，跨学期开考也使用这个截止。
6. **成绩交接。** 成绩模块维护成绩与更正流程，考试提供场次、阶段和考生名单。考试读取成绩模块的正考总评以计算期末补考资格。[项目需求及 G 类用例](../需求分析文档.md)

## MySQL 约束与需求追踪

| 用例 | 数据与规则 | 验证路径 |
| --- | --- | --- |
| E01 排考及发布 | 学期、课程与有效选课形成应考名单。检查考场容量、校历、人员及场地冲突，补缓考另查缓考审批和正考总评 | 同课跨班、跨学期或跨课程拒绝、空草稿归属、取消重排、事务回滚、末席并发、校历边界、成绩联动 |
| E02 安排监考 | `invigilation` 联合主键控制同场同教师仅分配一次 | 重复安排、教室引用、监考覆盖、教师课表冲突 |
| E03、E04 查询 | 学生按本人选课、老师按本人监考读取已发布的时间、考场及校区 | 角色权限、阶段筛选、校区字段 |
| E05 申请缓考 | `deferral_req` 按选课编号和阶段去重，约束证明及理由 | 开考边界、纯空白和长度、本人权限 |
| E06 审核缓考 | 条件写入保证只有一次待审转为已批准或已驳回 | 审批并发、维持原审批的改期重排 |

## 后端接口

以下路径均以 `/api/v1` 为前缀。登录接口返回会话 Cookie 和 CSRF 值，写请求同时提交 `X-CSRF-Token`。学生学号、教师工号与审核角色从登录会话确定。

| 用例 | 操作者与入口 | 写入及访问范围 |
| --- | --- | --- |
| E01 排考 | 授课老师 `GET /teacher/exam-courses`、`GET /teacher/exam-courses/{course_code}/roster`、`PUT /teacher/exam-courses/{course_code}/schedule`、`DELETE /teacher/exams/{exam_id}/candidates/{enrollment_id}` | 查询本人授课课程和名单，首次保存统一时间及本人考生，后续分配沿用场次。可移除草稿中的本人考生 |
| E01 发布与改期 | 教务 `GET /admin/exams`、`GET /admin/exams/{exam_id}`、`PATCH /admin/exams/{exam_id}/time`、`POST /admin/exams/{exam_id}/publish`、`POST /admin/exams/{exam_id}/unpublish`、`POST /admin/exams/{exam_id}/cancel` | 检查名单、时间、资源及监考覆盖后发布。改期保留场次编号。取消后保留原申请审批 |
| E02 监考 | 教务 `PUT /admin/exams/{exam_id}/invigilators`，教务或授课老师 `GET /exam-rooms` | 使用实际考场和有效教师。提交整场监考分配，可为同一考场安排多位监考 |
| E03、E04 查询 | 学生 `GET /me/exams`，教师 `GET /teacher/invigilations` | 查询本人已发布考试和监考安排。可按原开课学期 `term` 与阶段 `exam_period` 筛选 |
| E05 申请 | 学生 `POST /me/exams/{exam_id}/deferrals`、`GET /me/exam-deferrals` | 提交自己正考的原因及证明引用，只能查看本人材料与审核结果 |
| E06 审批 | 教务 `GET /admin/exam-deferrals`、`PATCH /admin/exam-deferrals/{enrollment_id}/{exam_period}` | 查询材料，按 `PENDING` 状态及正考开考时间审核，同一审批只生效一次 |
| E01 期末补缓考截止 | 教务 `PUT /admin/exam-follow-up-cutoffs/{term}` | 按原开课学期配置期末正考更正截止时间 |

## 测试入口

测试库由用例独立创建。安装 `tests/requirements.txt`，并设置 `DB_TEST_HOST`、`DB_TEST_PORT`、`DB_TEST_USER`、`DB_TEST_PASSWORD` 或本机套接字参数后，从仓库根目录运行以下命令。

```powershell
python -m pytest -q tests
python -B -X utf8 tests/exam_module/http_smoke.py
python tests/course_management/run_verify.py --with-exams
```

HTTP 验收走 Uvicorn、真实登录、Cookie、CSRF 和 MySQL，检查排考失败回滚、教务发布、校区显示、缓考申请和审批。配置 `EXAM_TEST_GRADE_SQL_DIR` 指向成绩分支的 `sql` 目录，可一并复验期末补考。测试按顺序加载 `06-grade-schema.sql`、`06-grade-routines.sql`、`06-grade-views.sql`，检查缺考、正常总评、提交时刻和更正截止。

MySQL 8.0.45 隔离库验收通过 26 项考试用例（含场次归属与成绩联动）、21 项课程管理用例及 17 项选课用例，真实 HTTP 冒烟也通过。新增场次用例覆盖直接写入跨学期或跨课程考生、同课跨班、空草稿查询和取消后的重排。成绩联动读取成绩分支提交 `5e0e38c` 的 SQL。

[考试测试数据与 HTTP 验收](../../tests/exam_module) · [成绩联动用例](../../tests/test_exam_grade_integration.py)

## v1 验收存档

以下记录保留原分支设计及当时的验收截图。早期 SQL 快照用于复验 v1 的测试样例。v2 正式安装按本页首节执行。

v1 存档包含可恢复的模拟测试库、测试脚本和实测证据。建库验证以项目 `8fe4961` 的基础表结构为基线，考试相关表按本方案重新建立。测试库中的选课、教学、账号和成绩数据均由脚本生成。

| 材料 | 入口 |
| --- | --- |
| 四表 DDL | [01-schema.sql](../../sql/exam-module/01-schema.sql) |
| 测试库 SQL 快照 | [test-snapshot.sql](../../sql/exam-module/test-snapshot.sql) |
| 后端接口与数据库验收 | [backend-acceptance.txt](results/backend-acceptance.txt) |
| 后端过程与结果截图 | [考试模块后端测试报告](results/考试模块后端测试报告.docx) |
| 测试用例、造数与角色查询 | [tests/exam_module](../../tests/exam_module) |
| 边界和并发实测 | [boundary-concurrency.txt](results/boundary-concurrency.txt) |
| 四档规模实测 | [scale.txt](results/scale.txt) |
| 快照恢复与 MySQL 原始输出 | [snapshot-and-mysql.txt](results/snapshot-and-mysql.txt) |
| 截图证据 | [考试模块测试报告（含 MySQL 原始输出）](results/考试模块测试报告（含%20MySQL%20原始输出）.docx) |

[早期 v2 验收记录](results/v2-acceptance.txt)记录的是成绩交接前的版本。

### v1 实测结果

| 检查 | 结果 |
| --- | --- |
| 边界、约束和事务 | 69/69 项通过。64 个请求分别竞争同一场次、最后一席、同一审批和同条成绩，四组各接受一笔写入 |
| 规模和对账 | 500、3,000、20,000 和 65,535 人四档通过。最大档排入 328 间考场并写入 65,535 条成绩。漏排、重复、超容量和缺监考均为 0 |
| SQL 快照恢复 | 在不同名称的隔离数据库恢复成功。4 场、11 条考生安排、7 条监考、4 条缓考、3 张成绩单、10 条成绩 |
| MySQL 客户端原始输出 | 快照恢复后复跑 7 组原始 SQL，规模测试输出最后一档的对账 SQL。Word 附录保留原始报错、受影响行数和返回值截图 |

规模测试每档对账三次，记录本机运行的中位数。Word 报告还记录了独立实例重启前后的逐行对账。复跑文本与 Word 截图均来自实际执行，计时随本机负载变化。

### 复跑 v1 存档

以下命令从仓库根目录运行。Windows 需要可用的 Python、Git 历史和 PATH 中的 MySQL 8.0 客户端、服务端及管理工具。默认测试通过共享内存启动临时实例，运行结束自动清理。基线提交须可从当前克隆读取，普通完整克隆包含此提交。

```powershell
python -B -X utf8 tests/exam_module/verify_snapshot.py --raw-mysql
python -B -X utf8 tests/exam_module/verify.py
python -B -X utf8 tests/exam_module/verify_scale.py --sizes 500 3000 20000 65535 --raw-mysql
```

复跑 64 路事务时使用已配置的独立本地 MySQL 和安装 PyMySQL 的 Python。脚本核对连接属于该配置目录下的实例，创建随机命名的复验库并于结束后清理。

```powershell
$examProfile = Join-Path $env:LOCALAPPDATA 'DatabaseCoursedesign/exam-module-test/client-admin.ini'
python -B -X utf8 tests/exam_module/verify.py --local-test-client $examProfile --scratch --pymysql --concurrency 64
```

需要手动查看快照时，使用自己的测试实例配置，导入到一个新建的空数据库。快照包含实验用的结构和模拟样例。服务连接配置由使用者本地提供。

```powershell
$examClient = 'C:/path/to/test-client.ini'
$examDatabase = 'exam_module_snapshot'
mysql "--defaults-file=$examClient" -e "CREATE DATABASE $examDatabase CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
Get-Content -LiteralPath 'sql/exam-module/test-snapshot.sql' -Raw -Encoding UTF8 |
    mysql "--defaults-file=$examClient" --default-character-set=utf8mb4 $examDatabase
Get-Content -LiteralPath 'tests/exam_module/sample-queries.sql' -Raw -Encoding UTF8 |
    mysql "--defaults-file=$examClient" --default-character-set=utf8mb4 --table $examDatabase
```
