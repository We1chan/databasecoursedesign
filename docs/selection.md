# 选课模块设计说明（v2）

> **本文件已作废（2026-12-14）**：正式文档以 `submit/` 下的三份 Word 为准（`01-需求分析文档.docx`、`02-系统设计文档.docx`、`03-数据库测试与优化报告.docx`）。本文件只作历史留档，内容不再同步，与 Word 不一致时以 Word 为准。

选课模块接在课程管理主干之后：学生选的是课程，记录落在教学班 `teaching_section` 上；名额读课程管理按教室座位维护的 `effective_capacity`；时间冲突读 `course_schedule` 的周次位图。

## 一、依据（12 月 8 日课堂指导，详见 [模块指导/03-选课.md](模块指导/03-选课.md)）

| 老师的意见 | 本模块的做法 |
|---|---|
| 选课跟教学班相关，不针对排课（B 02:56、06:03） | `enrollment.section_id` 外键指向 `teaching_section` |
| 学生直接选课程，而不是选 01 班、02 班（B 10:30） | 同一学期同一门课只能在一个教学班里（触发器检查） |
| 轮次“有的班先选、有的班后选……那就可以”（A 02:17） | `selection_round` 只表达正选（可分多轮）和退补选的时间窗与学分上限；面向哪些行政班由 `section_class` 决定，不另设范围表 |
| 选课记录和日志都留，一个记结果一个记过程（A 02:39） | `enrollment` + `enroll_log` |
| 名额可以按教室人数反推（B 11:26） | 名额上限 = `effective_capacity`（计划人数与有效排课最小教室座位数取小） |
| 要测：超容量、时间窗外、退选释放名额、必修自动置入且不能退、重复选课 | `tests/selection/run_verify.py` 第 2、3、4、7、9、13 项 |

## 二、部署顺序

```text
00-base-schema → 01-course-schema → 02-selection-schema → 02-selection-routines
→ 03-course-routines → 04-course-views → seed/01-bupt-2026-autumn
```

`02-selection-schema.sql` 替换了原来的 `02-selection-placeholder.sql`，`enrollment` 保留占位表的列（`enrollment_id`、`section_id`、`student_no`、`state`、`is_exempt`），课程管理的安检关 5、`v_student_timetable` 以及成绩、评教模块的表结构不用改；成绩种子里批量插选课记录的那条语句要按第五节换个写法。

## 三、表（5 张）

| 表 | 说明 |
|---|---|
| `selection_round` | 学期、名称、`MAIN` 正选 / `ADD_DROP` 退补选、起止时间、学分上限（含必修）、`OPEN` / `CLOSED` |
| `enrollment` | 学生 × 教学班唯一；`state` 已选 / 已退选 / 已结课；`is_exempt` 免听；`enroll_source` 必修置入 / 学生自选 / 教务调整；`study_type` 初修 / 重修 / 补修及所凭申请 |
| `enroll_log` | 每次状态变化一行：动作、前后状态、轮次、操作人、事由、时间 |
| `exempt_application` | 免听申请，挂选课记录；同一记录只能有一条待审申请 |
| `retake_application` | 重修 / 补修申请，挂学生 + 课程 + 学期；缴费状态与财务流水号；同一学期同一门课只能有一条待审或已通过的申请 |

## 四、写入入口

| 场景 | 存储过程 | 要点 |
|---|---|---|
| 教务设轮次 | `sp_open_selection_round` | 仅管理员；同学期轮次不重叠，退补选必须在全部正选结束后开始 |
| 必修置入 | `sp_auto_enroll_required` | 把绑定为 `MANDATORY` 的行政班在读学生置入对应教学班；可重复执行 |
| 学生选课 | `sp_select_course` | 本人账号、轮次开放且在时间窗内、限班选修范围、学分上限；重修 / 补修凭已通过且无需缴费或已缴费的申请，可越过行政班范围；退选过的记录重选时复用 |
| 学生退选 | `sp_drop_course` | 轮次时间窗内；必修课不能退 |
| 结算轮次 | `sp_close_selection_round` | 到点后关闭；最后一个正选轮次关闭时，停开已选人数低于最低开课人数的公共选修课，选课记录改为已退选 |
| 教务调整 | `sp_admin_adjust_selection` | 动作只能是 `ADD` / `DROP`（空值先拒），必须写事由；补选同样查重复课程、时间冲突和名额 |
| 免听 | `sp_submit_exempt_application` / `sp_review_exempt_application` | 通过时同一事务置 `is_exempt = 1`，该课不再占用课表时间 |
| 重修 / 补修 | `sp_submit_retake_application` / `sp_confirm_retake_payment` / `sp_review_retake_application` | 财务按流水号回写缴费，重复回写幂等 |

## 五、数据库层兜底（触发器，任何写法都生效）

`enrollment` 上的触发器保证名单、已选人数和日志始终一致，直接在 Workbench 里 `INSERT` / `UPDATE` 也一样：

1. 进入“已选”前检查（均走当前读）：学籍在读；教学班已发布（`SCHEDULED` / `OPEN` / `IN_PROGRESS`）；同学期同一门课没有选其他教学班；与本人已选且未免听的课不冲突（同星期、节次重叠、`week_mask` 相交）；若携带 `retake_app_id`，校验重修 / 补修申请归属、学期、课程、审批与缴费、修读类型匹配，且同一申请不同时用于两门在读课。
2. 占座：`UPDATE teaching_section SET enrolled_count = enrolled_count + 1 WHERE … AND status IN ('SCHEDULED','OPEN','IN_PROGRESS') AND enrolled_count < effective_capacity`，没更新到就报状态非法或“名额已满”，并发下不会超选；退选时减 1。
3. 写 `enroll_log`。存储过程通过会话变量 `@sel_ctx_*` 传入操作人、动作、轮次和事由；没经过存储过程的写入记为 `DIRECT_SQL`、操作人为空。
4. 必修课（必修置入的记录、本班 `MANDATORY` 绑定的教学班、初修时本人培养方案标为必修的课程）只能由教务调整或公选停开退掉，学生和直接 `UPDATE` 都退不掉。
5. 不能直接新增或从已退选改为 `COMPLETED`，不能改记录的学生和教学班，不能删除记录，已结课不能回退；免听只能设在“已选”的记录上，退选自动清除免听标记并撤回待审免听申请，取消免听会重新查冲突。

`selection_round` 上的触发器按学期行锁串行化校验轮次先后与时间重叠，同时拦截删除或跨学期移走最后一个正选轮次。

**直接写库时注意。** 选上、退选、重选会让触发器更新 `teaching_section.enrolled_count`，MySQL 不允许这样的语句本身再读 `teaching_section`（错误 1442）。所以批量造数据时不要写 `INSERT INTO enrollment … SELECT … FROM teaching_section …`，也不要用 `UPDATE enrollment JOIN teaching_section … SET state = 'DROPPED'`；先把教学班 ID 取到变量或临时表里再写。只改成 `COMPLETED` 不影响人数，可以带 `JOIN`。

```sql
INSERT INTO enrollment (section_id, student_no, state, is_exempt)
SELECT x.section_id, s.student_no, 'ENROLLED', 0
  FROM student s
  JOIN (SELECT @sec_se01 AS section_id UNION ALL SELECT @sec_net01) x
 WHERE s.class_no = '2024211301';
```

插入后不需要再手工重算 `enrolled_count`（重算也不会出错）。

## 六、与其他模块的约定

- **课程管理**：`enrolled_count` 由选课触发器维护，课程管理只读它（安检关 5、换小教室时的“容量低于已选人数”）。
- **考试、成绩、评教**：读 `enrollment(state, is_exempt, study_type)`。期末结课时可直接把 `ENROLLED` 改成 `COMPLETED`，不影响名额，日志记为 `DIRECT_SQL`。
- **退选截止**：由退补选轮次的结束时间决定，其他模块不再另加退选触发器。

## 七、验收

```bash
python3 tests/selection/run_verify.py                     # 默认连 Docker 容器 dbcd-mysql8
python3 tests/selection/run_verify.py --container "" --port 3306 --password xxx --keep-db
```

按真实教务顺序跑 17 项：

| # | 内容 | 对应 |
|---:|---|---|
| 1 | 无正选不能设退补选；退补选不能早于正选结束；正选不能延长进退补选；教师不能设轮次 | 评审第 5 条 |
| 2 | 必修按行政班自动置入 510 条，已选人数同步，重复执行不重复 | 老师测试清单 |
| 3 | 正选开放前选课被拒；用同学账号代选被拒 | 时间窗外 |
| 4 | 必修课学生退不掉（存储过程和直接 `UPDATE` 都拦） | 老师测试清单 |
| 5 | 限班选修：不在范围的行政班被拒 | |
| 6 | 学分上限；重复提交幂等 | |
| 7 | 同一门课不能选两个教学班 | 重复选课 |
| 8 | 时间冲突（周次位图相交 + 节次重叠） | |
| 9 | 名额已满：上限取计划人数与最小教室座位的较小值 | 超容量 |
| 10 | 20 个会话同时抢 5 个名额，恰好 5 人选上 | 并发 |
| 11 | 教务调整：空动作、无事由先拒；补选照样查冲突和名额；跨班补选留痕 | 评审第 2、3 条 |
| 12 | 正选结束停开人数不足的公共选修课；提前结算被拒；结算后正选关闭 | K11 |
| 13 | 退补选：退选立即释放名额；重选复用原记录，日志 `SELECT>DROP>SELECT` | 退选释放名额 |
| 14 | 免听：不能替别人申请；通过后可选同时段课程；取消免听重新查冲突 | K14、K15 |
| 15 | 补修：未通过或未缴费不能选；缴费回写幂等；通过后可跨班选课 | K13、K14 |
| 16 | 直接 `INSERT` 也占名额、留痕，之后正常退选人数回落；满员直接插入、删除、改教学班都被拦 | 评审第 4 条 |
| 17 | 全库逐班已选人数与记录一致、每条记录都有日志；名额、选课结果、教师名单视图 | K12、K18 |
