# 考试后端与 v2 数据库

考试 API 使用主干 v2 的公共表、课程、教学班、排课与选课接口。考试场次在同一学期内按课程、考试阶段和正考或补缓考归属。同课程的教学班共用场次，考生经选课记录关联各自的原教学班。

## 部署

在仓库根目录安装依赖并生成空库建表脚本。

    python -m pip install -r backend/requirements.txt
    python -m backend.exam_schema exam-v2.sql

将生成的脚本导入新建的 MySQL 8.0 数据库。已有 v2 数据库按主仓库的顺序接入 05 和 06 脚本。节次时间来自共享 period_time，测试或演示数据可用主仓库的 v2 种子或考试测试样例。设置应用使用的 DB_HOST、DB_PORT、DB_USER、DB_PASSWORD 和 DB_NAME。可使用 DB_SOCKET 连接本机套接字。

    python -m uvicorn backend.main:app

接口前缀为 /api/v1。生产使用 HTTPS 和安全会话 Cookie，本机纯 HTTP 测试可按测试脚本传入 COOKIE_SECURE=0。应用读取 v2 user_account 的身份和角色。管理员可用 python -m backend.auth 为对应的账号设置凭据，密码由终端交互输入。学生和教师须提供已存在的学号或工号。

## 接入与权限

- 授课老师根据原教学班的主讲关系安排学生。整门课共用考场名单和监考发布流程。
- 录分和成绩更正经考生的选课记录定位原教学班，并检查本班授课老师的 can_enter_score。代课身份无法由该字段取得考试录分权限。
- 同场使用一张成绩单。期末补考和缓考逐人区分，缺考资格依已发布课程总评判定。评教模块可通过 v_exam_grade_visibility_block(student_no, term_code) 提供成绩可见性限制。
- 考试使用 v2 教室号、楼宇和教室名。v2 的公共教室表暂无校区字段，响应中的 campus_code 和 campus_name 可为 null。

测试入口与数据库规则见 [考试模块说明](../docs/exam-module/README.md)。
