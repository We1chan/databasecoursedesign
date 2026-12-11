# 考试模块设计、数据库与测试

## v2 接入

正式安装从仓库根目录执行 `python -m backend.exam_schema exam-v2.sql`，将生成的脚本导入空库。部署顺序是 v2 00 至 04，再加载 05 考试四表及 API 支持和 06 考试成绩接口。使用主干 `term.start_date`、`teaching_section`、`course.assessment_type`、`course_schedule.week_mask` 及共享 `period_time`。录分只接受该生原教学班中具有 `can_enter_score` 资格的原授课老师，代课角色除外。

同一学期、课程、考试阶段和场次性质共用考场安排与成绩单。选课记录连接考生及原教学班。已有考试安排或缓考历史的选课记录保留学生和原教学班身份，转班使用新的选课记录。课程编号出现在其他学期时按开课学期独立排考。已发布课程总评可经按原教学班关联的成绩单提供，成绩发布仍由共享可见性契约控制。

- **退选截止。** 必修按学生培养方案和本人行政班的必修绑定认定。选修可以在原开课学期第 3 教学周周一 00:00（北京时间）之前退选。共享选课记录从有效状态转为已退选时执行校验。
- **期末校历。** 校历记录正常 16 个实际教学周的结束日（含当日）。期末正考从次日 00:00 起有两周可安排。连续教学的学期可按第 1 教学周起算 16 周，存在停课周或日历调整时直接填写实际结束日。排考和调课双向检查普通课的教室、考生及监考教师冲突。
- **正考成绩更正。** 教务按原开课学期和考试阶段配置起止时间。正考申请和批准改分在窗口内办理。在截止时刻可以发布期末补缓考。成绩模块负责在同一截止前确定用于补考资格的课程总评。

配置独立 MySQL 的 `DB_TEST_*` 环境变量后，从仓库根目录运行以下命令。

```powershell
python -m pytest -q tests
python -B -X utf8 tests/exam_module/http_smoke.py
```

[后端部署](../../backend/README.md) · [v2 复验结果](results/v2-acceptance.txt)

## v1 验收存档

以下记录保留原分支设计及当时的验收截图。早期 SQL 快照用于复验 v1 的测试样例。v2 正式安装按本页首节执行。


本分支交付考试模块后端、考试四表、可恢复的模拟测试库、测试脚本和实测证据。建库验证以项目 `8fe4961` 的基础表结构为基线，考试相关表按本方案重新建立。测试库中的选课、教学、账号和成绩数据均由脚本生成。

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

## 数据模型和去重依据

[考试与排考指导](../模块指导/04-考试与排考.md)要求说明数据的来源和去重依据。排课先确定当期开课的课程、老师、学分、考核方式和容量。学生选课后，每条有效选课结果确定一名学生、一门课和该生选择的授课老师。按**原开课学期、课程编号、授课教师工号**筛选和汇总有效选课，即得到实际教学班名单。考试模块通过选课编号查出学生、课程、原学期和老师。

| 表 | 一条记录的含义 | 主键和依赖 |
| --- | --- | --- |
| `exam` | 一场正考或补缓考的阶段、起止和发布状态 | 主键 `exam_id`。状态为草稿、已发布或已取消。课程和原学期经考生分配追溯到选课结果 |
| `exam_candidate` | 一条选课结果在一场考试中的考场分配 | 主键 `(exam_id, enrollment_id)`，分别引用考试、选课和教室 |
| `invigilation` | 一名教师在一场考试中的监考教室 | 主键 `(exam_id, teacher_no)`，引用考试、教师和教室 |
| `deferral_req` | 一条选课结果针对一个考试阶段的缓考申请与审核 | 主键 `(enrollment_id, exam_period)`，引用选课和审核账户 |

考试时间只在 `exam` 保存一次。考场清单、人数和学号由考生分配与选课结果查询，考试容量直接读教室基础表。一场考试使用多个考场时共享场次时间，改期只更新这一处。监考教师实际负责的教室需要单独记录，同一考场可以安排多名监考。考试标识由考试编号和选课编号定位，取消准考证号、座位号及其查询字段。补考和缓考的个人类别从资格和审批结果推导，场次只保存正考或补缓考的性质。

## 业务规则与事务边界

1. **场次和名单。** 排考纳入考试考核的有效选课，筛除已退选和异年同名课程。按课程编号、阶段和场次性质定位统一场次。上游课程编号须对应唯一原开课学期。首位成功排考的授课老师在锁定校历后，一次保存统一时间和自己授课组的首批考生，任一插入失败则整笔回滚。其他老师沿用场次安排自己授课的学生。所有应考名单齐全才发布。同一学号在同场只安排一次。
2. **时间和资源。** 期末正考安排在第 17–18 教学周。期中在教学周内安排时，把正常上课的师生和教室占用纳入核对。不同场次重叠时，教室、考生和监考老师不能重复占用。用半开区间判定冲突，查询条件为 `已有开始 < 新结束 AND 已有结束 > 新开始`，改期检查排除本场。
3. **教室和监考。** 场次可分多个房间，容量有余时不同授课组合用同间。分配时锁定相关资源，重算人数、检查启用状态和可用容量后写入。一名老师在同一场最多监考一间教室，授课与监考分别安排。新增监考前验证该场该教室已有考生，监考安排完成时核对每间考场至少一位监考。调走最后一名考生时同时调整对应监考。
4. **缓考材料与审批。** 同一选课结果在同一阶段只有一次申请。理由最多 500 字，证明引用最多 250 字，两项均至少包含一个非空白字符。申请、普通审核在正考开考前完成。审核更新限定待审状态，审批通过或驳回时记录审核人和审核时间。本人查询与审核人员访问证明按权限控制。改期沿用考试编号，取消重排沿用同一选课结果和阶段的原审批记录。
5. **生成补缓考名单。** 期中后续场次仅安排本阶段获批缓考的学生。期末正考参试状态为正常或缺考的学生，最终总评不合格时可参加补考。期末缓考后仍不合格的学生不进入补考名单。期末补考和缓考共用场次及成绩单，跨学期举行时保留原开课学期，按人区分参试类别。只有补考成绩加补考标记。
6. **成绩写入与发布。** 已发布的考试在结束时刻起可建单。同场共用一张成绩单，按学生原教学班授权录分。授权教师在录分窗口内提交，整场每位考生均有成绩或考试状态时，系统在同一事务记录提交并发布。已录成绩可同分重试，异分须走更正审批，待审期间保留原分数。正考申请更正及批准改分须在正考成绩更正窗口内。

## MySQL 约束与联调分工

| 范围 | 约束或检查 | 验证方法 |
| --- | --- | --- |
| 场次时间 | `ck_exam_time_order` 要求结束晚于开始，时间精度为毫秒 | 比较起止相同、反向以及 1 毫秒边界 |
| 单场考生与监考 | 联合主键阻止同场重复分房和同一老师重复分房监考。外键保证引用对象存在 | 对重复主键、无效选课、教师和考场直接执行 SQL |
| 缓考 | 联合主键按选课与阶段去重。`ck_deferral_material` 检查材料非空白。`ck_deferral_review` 检查审核状态、字段和时间先后 | 测试长度上下界、制表符、换行、全角空格、开考之前与开考时刻 |
| 跨行或跨模块规则 | 场次唯一、容量、名单完整、重叠冲突、监考覆盖、缓考资格与逐人录分由事务、上游输入和应用权限配合保证 | 真实 MySQL 事务复验，以模拟选课和成绩结果验证规则 |
| 成绩模块 | 场次关联的成绩单唯一，成绩单内逐条选课记录唯一，百分制范围闭合为 0–100 | 测试跨组录分、重复提交、录分窗口、同场补缓考分类与越界分数 |

材料校验从仅去除两端普通空格改为检查是否含有非空白字符，复验覆盖制表符、换行和全角空格。并发事务复验采用 PyMySQL 连接，分别核对创建场次、最后一席、审批和录分的写入结果。

与其他模块对接时，排课和选课提供校历、教室占用与实际选课结果。成绩模块提供最终合格判定并接收考试编号、阶段、名单和逐人参试类别。账号模块提供学生、教师身份及审核权限。快照内的成绩单结构和成绩视图用于验证这些交接。考试后端通过登录会话确定操作者，并在真实 MySQL 事务中保存排考、监考、缓考、成绩及更正记录。

## 需求追踪

对应项目的[需求分析文档](../需求分析文档.md)。下表记录当前分支的实现口径，供后续合并时与原文档同步。

| 用例 | 当前分支口径 | 已有证据 |
| --- | --- | --- |
| E01 排考（含补缓考） | 有效选课形成名单，授课老师确定场次时间并分配所授学生，期末补缓考合场 | 边界与并发、四档规模、补缓考成绩查询 |
| E02 安排监考 | 按考试与实际有考生的教室配置监考 | 重复监考、无效引用、考场监考覆盖 |
| E03 查询考试安排 | 根据本人选课查询已发布的时间、校区、考场 | 保留样例查询、Word 截图第 9 图 |
| E04 查询监考安排 | 按教师工号查询已发布场次的本人监考 | 保留样例查询、Word 截图第 10 图 |
| E05 缓考申请 | 按选课编号和考试阶段申请，校验理由与证明 | 长度和纯空白边界、原始约束报错 |
| E06 审核缓考申请 | 只审核待审、未开考的正考申请，审核结果随同阶段排考复用 | 64 路并发审批、时间边界和改期复验 |
| G03 录入成绩 | 考试结束时刻起建单，同场共用一张，逐人校验原授课老师 | 同课跨组权限、录分竞争、补缓考标记、百分制范围 |
| G04、G05 提交与系统发布 | 录分窗口内整场齐分，教师提交即发布 | 提交状态和学生成绩可见性见后端集成用例 |

## v1 实测结果

| 检查 | 结果 |
| --- | --- |
| 边界、约束和事务 | 69/69 项通过。64 个请求分别竞争同一场次、最后一席、同一审批和同条成绩，四组各接受一笔写入 |
| 规模和对账 | 500、3,000、20,000 和 65,535 人四档通过。最大档排入 328 间考场并写入 65,535 条成绩。漏排、重复、超容量和缺监考均为 0 |
| SQL 快照恢复 | 在不同名称的隔离数据库恢复成功。4 场、11 条考生安排、7 条监考、4 条缓考、3 张成绩单、10 条成绩 |
| MySQL 客户端原始输出 | 快照恢复后复跑 7 组原始 SQL，规模测试输出最后一档的对账 SQL。Word 附录保留原始报错、受影响行数和返回值截图 |

规模测试每档对账三次，记录本机运行的中位数。Word 报告还记录了独立实例重启前后的逐行对账。复跑文本与 Word 截图均来自实际执行，计时随本机负载变化。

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
| G01、G12 窗口和评分规则 | 教务 `PUT /admin/exam-grade-windows/{term}/{attempt_kind}`、`POST /admin/exam-grade-scales`，教务或教师 `GET /exam-grade-configuration` | 按原学期和正考或补缓考性质维护录分窗口，发布百分制或等级制规则 |
| G03 建单与录分 | 教师 `PUT /teacher/exams/{exam_id}/grade-sheet`、`PUT /teacher/exams/{exam_id}/grades/{enrollment_id}`、`PUT /teacher/exams/{exam_id}/grades` | 考试结束时刻起可建单。逐人校验原教学班录分权限，支持单条录分和整批事务 |
| G04、G05 提交与发布 | 教师 `GET /teacher/exams/{exam_id}/grade-sheet`、`POST /teacher/exams/{exam_id}/grade-sheet/submit`，教务 `GET /admin/exams/{exam_id}/grade-sheet` | 教师查看本人学生，有录分权限的教师在窗口内提交整场齐分的登记单，系统即时发布。教务可查询整场成绩单 |
| G09、G10 成绩更正 | 教师 `POST /teacher/exams/{exam_id}/grades/{enrollment_id}/corrections`、`GET /teacher/exams/{exam_id}/grade-corrections`，教务 `GET /admin/exam-grade-corrections`、`PATCH /admin/exam-grade-corrections/{request_id}` | 待审保留原分。批准时校验版本并写更正日志。正考申请和批准改分须在更正窗口内 |
| 已发布成绩 | 学生 `GET /me/exam-grades` | 按本人、发布状态和教评可见规则查询。补考成绩附补考标记，缓考分数按正常成绩显示 |

考试时间、录分窗口、审核时点使用校园当地时间，精度为毫秒。带偏移量的时间会转换到北京时间。普通课时刻按教学周、星期和教室所在校区的节次展开。排考、调课与选课都校验已占用的期中考试资源。多个考试写入按固定顺序锁住教学学期，成绩写入锁住对应考试和成绩单，失败时整笔事务回滚。

期末补考资格优先使用按原教学班关联的已发布课程总评。已发布总评标记为缺考（`ABSENT`）时，按已确定的不合格结果认定。只有正考缺考记录、尚无已发布的最终总评时，资格仍待确定，补缓考可保存草稿。总评合格的缺考学生不进入补考。百分制按成绩规则中的区间和 `passed` 判定，等级制按规则记录的合格状态判定。

### 安装与运行

在仓库根目录生成面向空数据库的 SQL，导入自行新建的考试数据库。生成器合并考试四表、项目基础表、会话权限和同场成绩单约束，成绩视图保留发布与教评规则。运行后端时使用对应的 `DB_HOST`、`DB_PORT`、`DB_NAME`、`DB_USER` 和 `DB_PASSWORD`。通过 `python -m backend.auth` 创建教师、学生、教务账号后，从 `/docs` 调用上表中的接口。

```powershell
$examSchema = Join-Path $env:TEMP ("exam-backend-" + [guid]::NewGuid().ToString("N") + ".sql")
python -m backend.exam_schema $examSchema
$examClient = 'C:/path/to/test-client.ini'
$examDatabase = 'exam_backend_dev'
mysql "--defaults-file=$examClient" -e "CREATE DATABASE $examDatabase CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
Get-Content -LiteralPath $examSchema -Raw -Encoding UTF8 |
    mysql "--defaults-file=$examClient" --default-character-set=utf8mb4 $examDatabase
$env:DB_NAME = $examDatabase
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

学期、课程、选课、教室及教师来自共用的基础数据。可通过上表接口配置成绩窗口与评分规则。最短写入流程是授课老师排考、教务配置监考并发布考试、授权教师在考试结束时刻起建单并录分、整场齐分后提交即发布成绩。

### 后端复验

HTTP 用例走真实登录、Cookie、CSRF 校验、FastAPI 和 MySQL，使用共用 `DB_TEST_*` 配置创建随机命名的空库。测试在空库导入部署 SQL，同时验证只读接口与早期快照的兼容性。

```powershell
python -m pytest -q tests
python -B -X utf8 tests/exam_module/http_smoke.py
```

| 规则 | 后端集成用例 |
| --- | --- |
| 排考与发布 | 教师归属、同名异年、时期边界、重复考生、同场跨组、教室容量、未知教室导致整笔回滚、最后一席竞争 |
| 冲突与监考 | 教室、学生、监考老师的时间重叠，1 毫秒交界，期中正常课，选课和调课反向校验，监考覆盖，改期及失败回滚 |
| 缓考 | 申请归属、证明查看权限、长度与纯空白、开考前 1 毫秒及开考时刻、改期重排、审批竞争 |
| 补缓考 | 期中资格隔离、期末未发布总评拦截、缺考合格与不合格、同场同单、原开课学期及独立成绩标记 |
| 成绩与更正 | 原教师权限、成绩范围与等级规则、窗口边界、拒绝异分重复、批量回滚、整场齐分提交、发布可见性、审核更正和版本冲突 |

v1 验收记录中，全仓回归通过 87 项及 7 个子测试。本机以 Uvicorn 启动服务，调用 HTTP 接口验证登录、排考、缓考审批、跨组录分拒绝和录分窗口，回查 MySQL 确认失败写入未留下记录。四组 64 路 HTTP 并发分别核对场次创建、最后一席、缓考审批和成绩首写。每组只有一个实际新增或状态变更。容量复验通过接口在同一考场安排 65,535 名考生，第 65,536 名被拒绝，人数与唯一考生数回查一致。数据库预检另通过 69 项。[实际运行记录](results/backend-acceptance.txt)

## 在本机复跑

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
